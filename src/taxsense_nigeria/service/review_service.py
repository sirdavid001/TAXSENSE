from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from taxsense_nigeria.api.logging import log_event
from taxsense_nigeria.classifier.models import ClassificationLabel, ClassificationType, TaxTag
from taxsense_nigeria.db.models import (
    ClassifierRun,
    ReviewAction,
    StatementUpload,
    Transaction,
    TransactionReviewEvent,
)
from taxsense_nigeria.db.review_repository import (
    TERMINAL_JOB_STATUSES,
    TERMINAL_UPLOAD_STATUSES,
    ReviewHistoryRow,
    ReviewRepository,
    TransactionStateRow,
)
from taxsense_nigeria.service.review_utils import (
    NOTE_MAX_LENGTH,
    build_effective_classification_hash,
    collapse_whitespace,
    metric_payload,
    normalize_review_note,
    normalize_why_classified,
    validate_override_combination,
)


MANUAL_REVIEW_CLASSIFIER_VERSION = "manual-review-v1"
MANUAL_REVIEW_PROMPT_VERSION = "manual-review-v1"
MANUAL_REVIEW_CONFIDENCE = Decimal("1.00")
MANUAL_DEPTH_AUDIT_THRESHOLD = 5
REVIEW_TIMEOUT_MS = 5000


@dataclass(slots=True)
class ReviewOverridePayload:
    classification_label: ClassificationLabel
    classification_type: ClassificationType
    tax_tag: TaxTag
    vat_flag: bool
    wht_applicable: bool
    why_classified: str


@dataclass(slots=True)
class ReviewResultItem:
    transaction: Transaction
    classifier_run: ClassifierRun
    upload: StatementUpload
    action: str
    review_group_id: UUID | None


@dataclass(slots=True)
class ReviewMutationResult:
    items: list[ReviewResultItem]
    idempotent: bool
    request_id: str | None
    review_group_id: UUID | None


class ReviewService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = ReviewRepository(session)

    async def list_review_issues(
        self,
        *,
        limit: int,
        offset: int,
        upload_id: UUID | None = None,
        date_from=None,
        date_to=None,
    ) -> list[TransactionStateRow]:
        return await self.repository.list_review_issues(
            limit=limit,
            offset=offset,
            upload_id=upload_id,
            date_from=date_from,
            date_to=date_to,
        )

    async def get_review_history(self, transaction_id: UUID) -> list[ReviewHistoryRow]:
        rows = await self.repository.get_review_history(transaction_id)
        if not rows:
            states = await self.repository.get_transaction_states([transaction_id], for_update=False)
            if not states:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"error": "transaction_not_found", "message": "Transaction not found"},
                )
        return rows

    async def review_transaction(
        self,
        *,
        transaction_id: UUID,
        action: str,
        actor_id: str,
        request_id: str | None,
        note: str | None,
        override: ReviewOverridePayload | None,
    ) -> ReviewMutationResult:
        return await self.review_transactions_bulk(
            transaction_ids=[transaction_id],
            action=action,
            actor_id=actor_id,
            request_id=request_id,
            note=note,
            override=override,
        )

    async def review_transactions_bulk(
        self,
        *,
        transaction_ids: list[UUID],
        action: str,
        actor_id: str,
        request_id: str | None,
        note: str | None,
        override: ReviewOverridePayload | None,
    ) -> ReviewMutationResult:
        if not transaction_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "empty_review_payload", "message": "transaction_ids must not be empty"},
            )
        if len(transaction_ids) > 500:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "too_many_transactions", "message": "Bulk review is limited to 500 transactions"},
            )

        unique_transaction_ids = sorted(set(transaction_ids))
        normalized_note = normalize_review_note(note)
        stored_note = collapse_whitespace(note) if note else None
        if stored_note == "":
            stored_note = None
        if stored_note is not None and len(stored_note) > NOTE_MAX_LENGTH:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "validation_error", "message": "note must be at most 1000 characters"},
            )

        try:
            async with self.session.begin():
                await self._configure_review_timeouts()
                replay_result = await self._handle_request_replay(
                    transaction_ids=unique_transaction_ids,
                    actor_id=actor_id,
                    request_id=request_id,
                )
                if replay_result is not None:
                    self._emit_review_metrics(
                        metric_name="classification_review_idempotent_total",
                        action=action,
                        actor_id=actor_id,
                        request_id=request_id,
                        item_count=len(replay_result.items),
                    )
                    self._emit_audit_logs(replay_result, actor_id=actor_id)
                    return replay_result

                states = await self.repository.get_transaction_states(unique_transaction_ids, for_update=True)
                if len(states) != len(unique_transaction_ids):
                    raise self._conflict_error("review_target_missing", "One or more transactions could not be found")

                latest_jobs = await self.repository.get_latest_jobs_by_upload_ids(
                    [state.transaction.upload_id for state in states]
                )
                latest_events = await self.repository.get_latest_review_events(unique_transaction_ids)

                review_group_id = uuid4() if len(unique_transaction_ids) > 1 else None
                pending_items: list[ReviewResultItem] = []
                pending_audit_depth_warnings: list[dict[str, object]] = []

                if all(
                    self._is_exact_idempotent_retry(
                        state=state,
                        latest_event=latest_events.get(state.transaction.id),
                        action=action,
                        actor_id=actor_id,
                        normalized_note=normalized_note,
                        override=override,
                    )
                    for state in states
                ):
                    idempotent_review_group_id = next(
                        (
                            latest_events[state.transaction.id].review_group_id
                            for state in states
                            if latest_events.get(state.transaction.id) is not None
                            and latest_events[state.transaction.id].review_group_id is not None
                        ),
                        None,
                    )
                    replay_result = ReviewMutationResult(
                        items=[
                            ReviewResultItem(
                                transaction=state.transaction,
                                classifier_run=state.classifier_run,
                                upload=state.upload,
                                action=action,
                                review_group_id=latest_events[state.transaction.id].review_group_id
                                if latest_events.get(state.transaction.id)
                                else None,
                            )
                            for state in states
                            if state.classifier_run is not None
                        ],
                        idempotent=True,
                        request_id=request_id,
                        review_group_id=idempotent_review_group_id,
                    )
                    self._emit_review_metrics(
                        metric_name="classification_review_idempotent_total",
                        action=action,
                        actor_id=actor_id,
                        request_id=request_id,
                        item_count=len(replay_result.items),
                    )
                    self._emit_audit_logs(replay_result, actor_id=actor_id)
                    return replay_result

                for state in states:
                    self._assert_reviewable_state(
                        state=state,
                        latest_job_status=latest_jobs.get(state.transaction.upload_id).status
                        if latest_jobs.get(state.transaction.upload_id)
                        else None,
                    )

                for state in states:
                    if state.classifier_run is None:
                        raise self._conflict_error(
                            "review_target_unclassified",
                            "The selected transaction does not have an effective classification to review",
                        )

                    manual_run, depth_warning = await self._create_manual_review_result(
                        state=state,
                        action=action,
                        actor_id=actor_id,
                        request_id=request_id,
                        note=stored_note,
                        override=override,
                        review_group_id=review_group_id,
                    )
                    review_event = await self.repository.create_review_event(
                        transaction_id=state.transaction.id,
                        prior_classifier_run_id=state.classifier_run.id,
                        resulting_classifier_run_id=manual_run.id,
                        action=action,
                        actor_id=actor_id,
                        note=stored_note,
                        review_group_id=review_group_id,
                        request_id=request_id,
                    )
                    await self.repository.resolve_transaction_review(
                        transaction=state.transaction,
                        classifier_run_id=manual_run.id,
                    )
                    stale_report_count = await self.repository.mark_latest_reports_stale_for_transaction(
                        transaction=state.transaction
                    )
                    pending_items.append(
                        ReviewResultItem(
                            transaction=state.transaction,
                            classifier_run=manual_run,
                            upload=state.upload,
                            action=review_event.action,
                            review_group_id=review_event.review_group_id,
                        )
                    )
                    if stale_report_count > 0:
                        log_event(
                            "taxsense.runtime",
                            "tax_report.stale_marked",
                            request_id=request_id,
                            upload_id=str(state.transaction.upload_id),
                            actor_id=actor_id,
                            report_count=stale_report_count,
                            stale_reason="CLASSIFICATION_CHANGED",
                        )
                        log_event(
                            "taxsense.metrics",
                            "metric",
                            **metric_payload(
                                "tax_report_stale_mark_total",
                                request_id=request_id,
                                upload_id=str(state.transaction.upload_id),
                                actor_id=actor_id,
                                report_count=stale_report_count,
                                stale_reason="CLASSIFICATION_CHANGED",
                            ),
                        )
                    if depth_warning is not None:
                        pending_audit_depth_warnings.append(depth_warning)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_409_CONFLICT:
                self._emit_review_metrics(
                    metric_name="classification_review_conflict_total",
                    action=action,
                    actor_id=actor_id,
                    request_id=request_id,
                    item_count=len(unique_transaction_ids),
                    error=exc.detail["error"] if isinstance(exc.detail, dict) else "review_conflict",
                )
            raise
        except IntegrityError:
            replay_result = await self._load_request_replay_result(
                transaction_ids=unique_transaction_ids,
                actor_id=actor_id,
                request_id=request_id,
            )
            if replay_result is not None:
                self._emit_review_metrics(
                    metric_name="classification_review_idempotent_total",
                    action=action,
                    actor_id=actor_id,
                    request_id=request_id,
                    item_count=len(replay_result.items),
                )
                self._emit_audit_logs(replay_result, actor_id=actor_id)
                return replay_result
            self._emit_review_metrics(
                metric_name="classification_review_conflict_total",
                action=action,
                actor_id=actor_id,
                request_id=request_id,
                item_count=len(unique_transaction_ids),
                error="review_write_conflict",
            )
            raise self._conflict_error(
                "review_write_conflict",
                "The review request conflicted with another write. Please retry.",
            ) from None
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "invalid_override", "message": str(exc)},
            ) from exc
        except (OperationalError, DBAPIError) as exc:
            if self._is_lock_timeout_error(exc):
                self._emit_review_metrics(
                    metric_name="classification_review_timeout_total",
                    action=action,
                    actor_id=actor_id,
                    request_id=request_id,
                    item_count=len(unique_transaction_ids),
                )
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error": "review_lock_timeout",
                        "message": "Classification review could not acquire the required locks in time",
                        "retryable": True,
                    },
                ) from exc
            raise

        result = ReviewMutationResult(
            items=pending_items,
            idempotent=False,
            request_id=request_id,
            review_group_id=review_group_id,
        )
        for warning in pending_audit_depth_warnings:
            log_event("taxsense.audit", "classification_review_depth_warning", **warning)
        self._emit_review_metrics(
            metric_name="classification_review_success_total",
            action=action,
            actor_id=actor_id,
            request_id=request_id,
            item_count=len(result.items),
        )
        self._emit_audit_logs(result, actor_id=actor_id)
        return result

    async def _configure_review_timeouts(self) -> None:
        dialect_name = self.session.bind.dialect.name if self.session.bind is not None else ""
        if dialect_name != "postgresql":
            return
        await self.session.execute(text(f"SET LOCAL lock_timeout = '{REVIEW_TIMEOUT_MS}ms'"))
        await self.session.execute(text(f"SET LOCAL statement_timeout = '{REVIEW_TIMEOUT_MS}ms'"))

    async def _handle_request_replay(
        self,
        *,
        transaction_ids: list[UUID],
        actor_id: str,
        request_id: str | None,
    ) -> ReviewMutationResult | None:
        if not request_id:
            return None
        events = await self.repository.get_review_events_by_request(actor_id=actor_id, request_id=request_id)
        if not events:
            return None
        existing_ids = {event.transaction_id for event in events}
        requested_ids = set(transaction_ids)
        if existing_ids != requested_ids:
            raise self._conflict_error(
                "request_id_reuse_conflict",
                "X-Request-ID has already been used for a different review payload",
            )
        return await self._load_request_replay_result(
            transaction_ids=transaction_ids,
            actor_id=actor_id,
            request_id=request_id,
        )

    async def _load_request_replay_result(
        self,
        *,
        transaction_ids: list[UUID],
        actor_id: str,
        request_id: str | None,
    ) -> ReviewMutationResult | None:
        if not request_id:
            return None
        events = await self.repository.get_review_events_by_request(actor_id=actor_id, request_id=request_id)
        if not events:
            return None
        states = await self.repository.get_transaction_states(transaction_ids, for_update=False)
        states_by_id = {state.transaction.id: state for state in states}
        review_group_id = next((event.review_group_id for event in events if event.review_group_id is not None), None)
        items: list[ReviewResultItem] = []
        for event in events:
            state = states_by_id.get(event.transaction_id)
            if state is None or state.classifier_run is None:
                continue
            items.append(
                ReviewResultItem(
                    transaction=state.transaction,
                    classifier_run=state.classifier_run,
                    upload=state.upload,
                    action=event.action,
                    review_group_id=event.review_group_id,
                )
            )
        return ReviewMutationResult(
            items=items,
            idempotent=True,
            request_id=request_id,
            review_group_id=review_group_id,
        )

    def _assert_reviewable_state(
        self,
        *,
        state: TransactionStateRow,
        latest_job_status: str | None,
    ) -> None:
        if not state.transaction.is_active:
            raise self._conflict_error("transaction_inactive", "Only active transactions can be reviewed")
        if state.upload.status not in TERMINAL_UPLOAD_STATUSES:
            raise self._conflict_error(
                "upload_not_finalized",
                "Transactions can be reviewed only after the latest upload job reaches a terminal state",
            )
        if latest_job_status not in TERMINAL_JOB_STATUSES:
            raise self._conflict_error(
                "upload_not_finalized",
                "Transactions can be reviewed only after the latest upload job reaches a terminal state",
            )
        if not state.transaction.review_required:
            raise self._conflict_error(
                "already_resolved",
                "This transaction no longer requires classification review",
            )

    def _is_exact_idempotent_retry(
        self,
        *,
        state: TransactionStateRow,
        latest_event: TransactionReviewEvent | None,
        action: str,
        actor_id: str,
        normalized_note: str | None,
        override: ReviewOverridePayload | None,
    ) -> bool:
        current_run = state.classifier_run
        if current_run is None or current_run.origin != "MANUAL" or latest_event is None:
            return False
        if latest_event.resulting_classifier_run_id != current_run.id:
            return False
        if latest_event.action != action or latest_event.actor_id != actor_id:
            return False
        if normalize_review_note(latest_event.note) != normalized_note:
            return False
        intended_hash = self._build_requested_hash(
            current_run=current_run,
            action=action,
            override=override,
        )
        return current_run.effective_classification_hash == intended_hash

    def _build_requested_hash(
        self,
        *,
        current_run: ClassifierRun,
        action: str,
        override: ReviewOverridePayload | None,
    ) -> str:
        if action == ReviewAction.APPROVE_AS_IS.value:
            return current_run.effective_classification_hash
        if override is None:
            raise self._conflict_error("invalid_override", "Override payload is required for OVERRIDE actions")
        return build_effective_classification_hash(
            classification_label=override.classification_label,
            classification_type=override.classification_type,
            tax_tag=override.tax_tag,
            vat_flag=override.vat_flag,
            wht_applicable=override.wht_applicable,
            why_classified=override.why_classified,
        )

    async def _create_manual_review_result(
        self,
        *,
        state: TransactionStateRow,
        action: str,
        actor_id: str,
        request_id: str | None,
        note: str | None,
        override: ReviewOverridePayload | None,
        review_group_id: UUID | None,
    ) -> tuple[ClassifierRun, dict[str, object] | None]:
        source_run = state.classifier_run
        if source_run is None:
            raise self._conflict_error(
                "review_target_unclassified",
                "The selected transaction does not have an effective classification to review",
            )

        if action == ReviewAction.OVERRIDE.value:
            if override is None:
                raise self._conflict_error("invalid_override", "Override payload is required for OVERRIDE actions")
            validate_override_combination(
                classification_label=override.classification_label,
                classification_type=override.classification_type,
                tax_tag=override.tax_tag,
                vat_flag=override.vat_flag,
                wht_applicable=override.wht_applicable,
            )
            classification_label = override.classification_label.value
            classification_type = override.classification_type.value
            tax_tag = override.tax_tag.value
            vat_flag = override.vat_flag
            wht_applicable = override.wht_applicable
            why_classified = normalize_why_classified(override.why_classified)
            effective_hash = build_effective_classification_hash(
                classification_label=override.classification_label,
                classification_type=override.classification_type,
                tax_tag=override.tax_tag,
                vat_flag=override.vat_flag,
                wht_applicable=override.wht_applicable,
                why_classified=why_classified,
            )
        else:
            classification_label = source_run.classification_label
            classification_type = source_run.classification_type
            tax_tag = source_run.tax_tag
            vat_flag = source_run.vat_flag
            wht_applicable = source_run.wht_applicable
            why_classified = normalize_why_classified(source_run.why_classified)
            effective_hash = source_run.effective_classification_hash

        decision_trace = [
            f"review_action={action}",
            f"source_classifier_run_id={source_run.id}",
            f"actor_id={actor_id}",
        ]
        if request_id:
            decision_trace.append(f"request_id={request_id}")

        manual_run = await self.repository.create_manual_classifier_run(
            source_classifier_run=source_run,
            classification_label=classification_label,
            classification_type=classification_type,
            tax_tag=tax_tag,
            vat_flag=vat_flag,
            wht_applicable=wht_applicable,
            why_classified=why_classified,
            decision_trace=decision_trace,
            effective_classification_hash=effective_hash,
            confidence=MANUAL_REVIEW_CONFIDENCE,
            classified_at=datetime.now(timezone.utc),
        )

        new_manual_depth = await self.repository.get_manual_chain_depth(manual_run.id)
        depth_warning = None
        if new_manual_depth > MANUAL_DEPTH_AUDIT_THRESHOLD:
            depth_warning = {
                "transaction_id": str(state.transaction.id),
                "actor_id": actor_id,
                "request_id": request_id,
                "manual_depth": new_manual_depth,
                "review_group_id": str(review_group_id) if review_group_id else None,
            }
        return manual_run, depth_warning

    def _emit_audit_logs(
        self,
        result: ReviewMutationResult,
        *,
        actor_id: str,
    ) -> None:
        for item in result.items:
            log_event(
                "taxsense.audit",
                "classification_review",
                transaction_id=str(item.transaction.id),
                actor_id=actor_id,
                action=item.action,
                classification_hash=item.classifier_run.effective_classification_hash,
                request_id=result.request_id,
                review_group_id=str(item.review_group_id) if item.review_group_id else None,
                idempotent=result.idempotent,
            )

    def _emit_review_metrics(
        self,
        *,
        metric_name: str,
        action: str,
        actor_id: str,
        request_id: str | None,
        item_count: int,
        error: str | None = None,
    ) -> None:
        log_event(
            "taxsense.metrics",
            "metric",
            **metric_payload(
                metric_name,
                action=action,
                actor_id=actor_id,
                request_id=request_id,
                item_count=item_count,
                error=error,
            ),
        )

    def _conflict_error(self, error: str, message: str) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": error, "message": message},
        )

    def _is_lock_timeout_error(self, exc: Exception) -> bool:
        message = str(exc).lower()
        return any(
            token in message
            for token in (
                "lock timeout",
                "statement timeout",
                "could not obtain lock",
                "database is locked",
                "deadlock detected",
            )
        )
