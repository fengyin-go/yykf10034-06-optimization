"""成绩单批量确认（批次确认）领域服务。

业务规则（对应需求）：
  - 裁判按「赛事 + 轮次」圈定一轮待确认成绩，一次办理只处理明确选中的这一轮，
    同队伍在其他轮次的成绩不受影响。
  - 批次确认回执逐条核对每条成绩，且回执条目关联到实际比赛（赛程 id / 对阵）。
  - 同一场比赛存在有效（受理中）申诉时，该场成绩被冻结，只能记为「申诉冻结」，
    不得成为本轮晋级的确认依据，也不得写入已确认结果。
  - 整批办理可中断、可重试：已经生效（已确认并入榜）的条目不会重复确认、重复累计，
    批次保留「处理中断」状态并能找回仍在等待处理的比赛。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 回执条目状态
ITEM_CONFIRMED = "已确认"      # 成绩有效，已确认并计入排名
ITEM_FROZEN = "申诉冻结"       # 所属场次有有效申诉，资格受影响，不能确认
ITEM_SKIPPED = "已确认跳过"    # 重试时发现此前已生效，幂等跳过
ITEM_PENDING = "待处理"        # 尚未办理（中断后等待续做）

# 批次状态
BATCH_PROCESSING = "处理中断"   # 仍有等待处理或冻结中的条目，可续做
BATCH_DONE = "已办结"          # 本轮所有成绩均已确认（无遗留待处理）


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class ScoreBatchService(BaseModuleService):
    MODULE = "score_batch"
    ENTITY = "批次确认回执"
    OPERATION_TERM = "批量确认"
    LIST_FIELDS = ["关联赛事", "轮次", "办理时间", "批次状态", "备注说明"]
    REQUIRED_FIELDS = ["关联赛事", "轮次"]
    STATUS_ORDER = [BATCH_PROCESSING, BATCH_DONE]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    # ─────────────────────────────────────────
    # 轮次圈选：找出明确选中的一轮里全部赛程与成绩
    # ─────────────────────────────────────────
    def _round_schedules(self, event_name: str, round_name: str) -> list[dict[str, Any]]:
        return [
            s for s in store.rows("schedule")
            if str(s.get("关联赛事", "")).strip() == event_name.strip()
            and str(s.get("轮次", "")).strip() == round_name.strip()
        ]

    def _round_scores(self, event_name: str, round_name: str) -> list[dict[str, Any]]:
        from app.services.cross_module import resolve_schedule
        schedule_ids = {str(s["id"]) for s in self._round_schedules(event_name, round_name)}
        result: list[dict[str, Any]] = []
        for score in store.rows("score"):
            schedule = resolve_schedule(score)
            if schedule is not None and str(schedule.get("id", "")) in schedule_ids:
                result.append(score)
        return result

    # ─────────────────────────────────────────
    # 单条回执快照：把一条成绩当前的真实状态固化到回执
    # ─────────────────────────────────────────
    def _build_item(self, score: dict[str, Any]) -> dict[str, Any]:
        from app.services.cross_module import (
            active_protests_for_schedule,
            is_schedule_frozen,
            resolve_schedule,
        )
        schedule = resolve_schedule(score)
        schedule_id = schedule["id"] if schedule is not None else None
        frozen = is_schedule_frozen(schedule_id) if schedule_id is not None else False
        protest_ids = (
            [p.get("id") for p in active_protests_for_schedule(schedule_id)]
            if schedule_id is not None else []
        )

        if frozen:
            item_status = ITEM_FROZEN
        elif score.get("status") == "已确认" or score.get("积分已入榜"):
            # 重开批次：此前已生效的条目直接标记，不再重复办理。
            item_status = ITEM_SKIPPED
        else:
            item_status = ITEM_PENDING

        return {
            "成绩id": score.get("id"),
            "赛程id": schedule_id,
            "对阵双方": str(schedule.get("对阵双方", "")) if schedule else "",
            "队伍名称": score.get("队伍名称", ""),
            "得分值": score.get("得分值", ""),
            "条目状态": item_status,
            "关联申诉": protest_ids,
            "入榜标记": bool(score.get("积分已入榜")),
        }

    # ─────────────────────────────────────────
    # 创建批次：圈定一轮，生成逐条回执（不立即改动成绩）
    # ─────────────────────────────────────────
    def create_batch(self, event_name: str, round_name: str) -> tuple[dict[str, Any] | None, str]:
        if not event_name.strip() or not round_name.strip():
            return None, "批量确认必须明确指定赛事与轮次"
        schedules = self._round_schedules(event_name, round_name)
        if not schedules:
            return None, f"赛事「{event_name}」轮次「{round_name}」下没有可办理的赛程"

        scores = self._round_scores(event_name, round_name)
        if not scores:
            return None, f"赛事「{event_name}」轮次「{round_name}」下没有成绩单"

        items = [self._build_item(score) for score in scores]
        batch = {
            "id": self._next_id(),
            "关联赛事": event_name.strip(),
            "轮次": round_name.strip(),
            "办理时间": _now(),
            "批次状态": BATCH_PROCESSING,
            "赛程ids": [s["id"] for s in schedules],
            "成绩ids": [s["id"] for s in scores],
            "回执条目": items,
            "重试次数": 0,
            "备注说明": f"圈定 {len(schedules)} 场比赛、{len(items)} 条成绩",
            "status": BATCH_PROCESSING,
            "pending": True,
            "abnormal": any(item["条目状态"] == ITEM_FROZEN for item in items),
        }
        store.rows(self.MODULE).append(batch)
        return batch, (
            f"已圈定赛事「{event_name}」轮次「{round_name}」："
            f"{len(schedules)} 场比赛、{len(items)} 条成绩，等待批量确认"
        )

    def _next_id(self) -> int:
        return max((int(row.get("id", 0)) for row in store.rows(self.MODULE)), default=0) + 1

    # ─────────────────────────────────────────
    # 办理 / 重试批次：逐条处理，冻结跳过、已生效幂等、可中断续做
    # ─────────────────────────────────────────
    def process_batch(self, batch_id: int) -> tuple[dict[str, Any] | None, str]:
        batch = store.find(self.MODULE, batch_id)
        if batch is None:
            return None, f"批次确认回执 {batch_id} 不存在"

        from app.services.cross_module import (
            freeze_scores_for_schedule,
            is_schedule_frozen,
        )
        from app.services import service_for

        score_service = service_for("score")
        confirmed_now: list[int] = []
        frozen_now: list[int] = []
        skipped: list[int] = []
        still_pending: list[int] = []

        for item in batch["回执条目"]:
            score_id = int(item["成绩id"])
            score = store.find("score", score_id)
            if score is None:
                item["条目状态"] = ITEM_PENDING
                still_pending.append(score_id)
                continue

            schedule_id = item.get("赛程id")

            # 规则 1：有效申诉冻结 → 不确认、不入榜，仅冻结并记录资格受影响。
            if schedule_id is not None and is_schedule_frozen(schedule_id):
                freeze_scores_for_schedule(
                    schedule_id,
                    f"批次 {batch_id} 办理时检测到受理中申诉"
                    f"（申诉单 {'、'.join(map(str, item.get('关联申诉', [])))}）",
                )
                item["条目状态"] = ITEM_FROZEN
                item["入榜标记"] = False
                frozen_now.append(score_id)
                continue

            # 规则 2：此前已生效 → 幂等跳过，不重复确认、不重复累计积分。
            if score.get("status") == "已确认" or score.get("积分已入榜"):
                # 补写持久幂等标记（如裁决改判已直接置为已确认但未打标），保证状态自洽。
                if not score.get("积分已入榜"):
                    score["积分已入榜"] = True
                item["条目状态"] = ITEM_SKIPPED
                item["入榜标记"] = True
                skipped.append(score_id)
                continue

            # 规则 3：正常成绩 → 走单条确认动作（内含申诉防护与排名联动）。
            entry, _ = score_service.run_action(score_id, "确认成绩")
            if entry is not None and entry.get("status") == "已确认":
                item["条目状态"] = ITEM_CONFIRMED
                item["入榜标记"] = bool(entry.get("积分已入榜"))
                confirmed_now.append(score_id)
            else:
                # 办理过程中新出现冻结等情况，保留为待处理，等待续做。
                item["条目状态"] = ITEM_PENDING
                still_pending.append(score_id)

        # 刷新每条回执的实时关联信息，确保重开能看到两场当前真实状态。
        self._refresh_items(batch)

        has_pending = any(i["条目状态"] == ITEM_PENDING for i in batch["回执条目"])
        has_frozen = any(i["条目状态"] == ITEM_FROZEN for i in batch["回执条目"])
        if has_pending or has_frozen:
            batch["批次状态"] = BATCH_PROCESSING
            batch["status"] = BATCH_PROCESSING
            batch["pending"] = True
        else:
            batch["批次状态"] = BATCH_DONE
            batch["status"] = BATCH_DONE
            batch["pending"] = False
        batch["abnormal"] = has_frozen
        batch["重试次数"] = int(batch.get("重试次数", 0)) + 1
        batch["办理时间"] = _now()

        message = self._summary_message(batch, confirmed_now, frozen_now, skipped, still_pending)
        return batch, message

    def _refresh_items(self, batch: dict[str, Any]) -> None:
        """重开/办理后按当前真实数据重建回执，保留已确定的条目状态语义。"""
        refreshed: list[dict[str, Any]] = []
        for item in batch["回执条目"]:
            score = store.find("score", int(item["成绩id"]))
            if score is None:
                refreshed.append(item)
                continue
            fresh = self._build_item(score)
            # 已经在本批次确认过的，保留「已确认」语义，不被 _build_item 的跳过态覆盖。
            if item["条目状态"] == ITEM_CONFIRMED:
                fresh["条目状态"] = ITEM_CONFIRMED
            refreshed.append(fresh)
        batch["回执条目"] = refreshed

    def reopen_batch(self, batch_id: int) -> tuple[dict[str, Any] | None, str]:
        """重开批次查看两场状态（只读刷新回执，不改变成绩）。"""
        batch = store.find(self.MODULE, batch_id)
        if batch is None:
            return None, f"批次确认回执 {batch_id} 不存在"
        self._refresh_items(batch)
        waiting = [i["成绩id"] for i in batch["回执条目"] if i["条目状态"] == ITEM_PENDING]
        frozen = [i["成绩id"] for i in batch["回执条目"] if i["条目状态"] == ITEM_FROZEN]
        return batch, (
            f"批次 {batch_id} 当前：待处理 {len(waiting)} 条、申诉冻结 {len(frozen)} 条，"
            f"可对等待处理的比赛续做"
        )

    def _summary_message(
        self,
        batch: dict[str, Any],
        confirmed_now: list[int],
        frozen_now: list[int],
        skipped: list[int],
        still_pending: list[int],
    ) -> str:
        parts = [
            f"本轮新确认 {len(confirmed_now)} 条",
            f"申诉冻结 {len(frozen_now)} 条",
            f"已生效跳过 {len(skipped)} 条",
            f"待处理 {len(still_pending)} 条",
        ]
        head = (
            f"批次 {batch['id']}（{batch['关联赛事']} · {batch['轮次']}）办理结果："
            + "，".join(parts)
        )
        if frozen_now:
            head += "；冻结场次的待裁分数未写入已确认结果，不参与本轮晋级"
        if still_pending or frozen_now:
            head += "；批次处于处理中断，可重试续做，已生效条目不重复入榜"
        return head

    # ─────────────────────────────────────────
    # 供排名统计读取：按轮次取最近一次批次回执
    # ─────────────────────────────────────────
    def latest_batch_for_round(self, event_name: str, round_name: str) -> dict[str, Any] | None:
        candidates = [
            b for b in store.rows(self.MODULE)
            if b.get("关联赛事") == event_name and b.get("轮次") == round_name
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda b: int(b.get("id", 0)))
