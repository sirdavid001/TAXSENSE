from __future__ import annotations

from datetime import date
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from taxsense_nigeria.classifier.models import PipelineClassificationRecord
from taxsense_nigeria.db.models import ClassifierRun, ClassifierRunOrigin
from taxsense_nigeria.service.review_utils import build_effective_classification_hash


class ClassifierRunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _build_model(self, record: PipelineClassificationRecord) -> ClassifierRun:
        return ClassifierRun(
            description_masked=record.transaction.description_masked,
            amount=round(record.transaction.amount, 2),
            direction=record.transaction.direction.value,
            currency=record.transaction.currency,
            transaction_date=date.fromisoformat(record.transaction.date),
            self_transfer_hint=record.transaction.self_transfer_hint,
            business_context_hint=record.transaction.business_context_hint,
            merchant_pattern_hint=record.transaction.merchant_pattern_hint.value
            if record.transaction.merchant_pattern_hint
            else None,
            classification_label=record.result.classification_label.value,
            classification_type=record.result.type.value,
            tax_tag=record.result.tax_tag.value,
            vat_flag=record.result.vat_flag,
            wht_applicable=record.result.wht_applicable,
            confidence=round(record.result.confidence, 2),
            why_classified=record.result.why_classified,
            requires_user_input=record.result.requires_user_input,
            decision_trace=list(record.decision_trace),
            origin=ClassifierRunOrigin.AUTO.value,
            source_classifier_run_id=None,
            effective_classification_hash=build_effective_classification_hash(
                classification_label=record.result.classification_label,
                classification_type=record.result.type,
                tax_tag=record.result.tax_tag,
                vat_flag=record.result.vat_flag,
                wht_applicable=record.result.wht_applicable,
                why_classified=record.result.why_classified,
            ),
            classifier_version=record.classifier_version,
            prompt_version=record.prompt_version,
            classified_at=record.classified_at,
        )

    async def create_from_record(
        self,
        record: PipelineClassificationRecord,
        *,
        commit: bool = True,
    ) -> ClassifierRun:
        model = self._build_model(record)
        self.session.add(model)
        await self.session.flush()
        if commit:
            await self.session.commit()
            await self.session.refresh(model)
        return model

    async def create_from_records(
        self,
        records: list[PipelineClassificationRecord],
        *,
        commit: bool = True,
    ) -> list[ClassifierRun]:
        models = [self._build_model(record) for record in records]
        self.session.add_all(models)
        await self.session.flush()
        if commit:
            await self.session.commit()
            for model in models:
                await self.session.refresh(model)
        return models

    async def get_by_id(self, run_id: UUID) -> ClassifierRun | None:
        return await self.session.get(ClassifierRun, run_id)

    async def list_runs(
        self,
        *,
        limit: int,
        offset: int,
        direction: str | None = None,
        classification_label: str | None = None,
        requires_user_input: bool | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> list[ClassifierRun]:
        statement: Select[tuple[ClassifierRun]] = select(ClassifierRun)
        if direction is not None:
            statement = statement.where(ClassifierRun.direction == direction)
        if classification_label is not None:
            statement = statement.where(ClassifierRun.classification_label == classification_label)
        if requires_user_input is not None:
            statement = statement.where(ClassifierRun.requires_user_input == requires_user_input)
        if from_date is not None:
            statement = statement.where(ClassifierRun.transaction_date >= from_date)
        if to_date is not None:
            statement = statement.where(ClassifierRun.transaction_date <= to_date)
        statement = statement.order_by(ClassifierRun.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(statement)
        return list(result.scalars().all())
