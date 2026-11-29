"""批量办理专用路由：成绩轮次批量确认、批次续做、排名晋级校验与确认。

这些接口是对通用资源路由的补充，承载「一次办理多条成绩」的批处理语义；
通用的查询/登记/单条动作仍走 resource 路由。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.ranking import RankingService
from app.services.score_batch import ScoreBatchService

router = APIRouter(prefix="/api", tags=["批量办理"])


class RoundPayload(BaseModel):
    event: str = Field(..., description="关联赛事名称")
    round: str = Field(..., description="轮次名称")


class BatchIdPayload(BaseModel):
    batch_id: int


class BatchResult(BaseModel):
    ok: bool
    message: str
    data: dict[str, Any] | None = None


def _batch_service() -> ScoreBatchService:
    return ScoreBatchService()


@router.post("/score-batches", response_model=BatchResult)
def create_score_batch(payload: RoundPayload) -> BatchResult:
    """按赛事 + 轮次圈定一轮成绩，生成批次确认回执（不立即改动成绩）。"""
    batch, message = _batch_service().create_batch(payload.event, payload.round)
    return BatchResult(ok=batch is not None, message=message, data=batch)


@router.post("/score-batches/{batch_id}/process", response_model=BatchResult)
def process_score_batch(batch_id: int) -> BatchResult:
    """办理或重试批次：逐条确认、冻结跳过、已生效幂等，支持中断续做。"""
    batch, message = _batch_service().process_batch(batch_id)
    return BatchResult(ok=batch is not None, message=message, data=batch)


@router.post("/score-batches/{batch_id}/reopen", response_model=BatchResult)
def reopen_score_batch(batch_id: int) -> BatchResult:
    """重开批次查看两场当前状态，并找回等待处理的比赛。"""
    batch, message = _batch_service().reopen_batch(batch_id)
    return BatchResult(ok=batch is not None, message=message, data=batch)


@router.post("/ranking/promotion-review", response_model=BatchResult)
def promotion_review(payload: RoundPayload) -> BatchResult:
    """排名统计办理晋级前读取该轮回执，分开校验可用分数与受申诉影响资格。"""
    result, message = RankingService().review_round_promotion(payload.event, payload.round)
    return BatchResult(ok=result is not None, message=message, data=result)


@router.post("/ranking/promotion-confirm", response_model=BatchResult)
def promotion_confirm(payload: RoundPayload) -> BatchResult:
    """确认晋级：只把资格可用的队伍排名置为已确认，受限队伍不写入。"""
    result, message = RankingService().confirm_round_promotion(payload.event, payload.round)
    return BatchResult(ok=result is not None, message=message, data=result)
