"""排名统计领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

晋级办理（对应需求）：
  - 办理晋级前先读取该轮的「批次确认回执」。
  - 分开校验：可以使用的分数（回执中已确认）与仍受申诉影响的资格（回执中申诉冻结）。
  - 受申诉冻结的队伍不得把待裁分数写入已确认排名；只有全部成绩可确认的队伍才办理晋级。
  - 晋级办理严格限定在本轮回执覆盖的队伍，不触及同赛事其他轮次 / 其他队伍的排名。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

ITEM_PENDING = "待处理"


class RankingService(BaseModuleService):
    MODULE = "ranking"
    ENTITY = "排名单"
    OPERATION_TERM = "确认排名"
    LIST_FIELDS = ["关联赛事", "队伍名称", "总积分", "胜场数", "净胜分", "排名", "统计时间", "备注说明"]
    REQUIRED_FIELDS = ["关联赛事", "队伍名称"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已公布"]
    ACTION_RULES = {"确认排名": "已确认", "重新计算": "待确认", "公布排名": "已公布"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 领域约束：单条确认排名时，若该队伍在本赛事仍有受有效申诉冻结的成绩，则拦截。
        if action == "确认排名":
            blocked = self._blocked_by_frozen_score(entry_id)
            if blocked is not None:
                return None, blocked
        return super().run_action(entry_id, action)

    def _blocked_by_frozen_score(self, entry_id: int) -> str | None:
        from app.services.cross_module import is_schedule_frozen, resolve_schedule
        ranking = self.get_entry(entry_id)
        if ranking is None:
            return None
        event_name = str(ranking.get("关联赛事", ""))
        team_name = str(ranking.get("队伍名称", ""))
        for score in store.rows("score"):
            if str(score.get("队伍名称", "")) != team_name:
                continue
            schedule = resolve_schedule(score)
            if schedule is None or str(schedule.get("关联赛事", "")) != event_name:
                continue
            if is_schedule_frozen(schedule["id"]):
                return (
                    f"排名单 {entry_id}（队伍「{team_name}」）依赖的赛程"
                    f"「{schedule.get('对阵双方', schedule['id'])}」存在受理中申诉，"
                    "待裁分数不得写入已确认排名"
                )
        return None

    # ─────────────────────────────────────────
    # 晋级校验：读取该轮回执，分开「可用分数」与「受申诉影响资格」
    # ─────────────────────────────────────────
    def review_round_promotion(
        self, event_name: str, round_name: str
    ) -> tuple[dict[str, Any] | None, str]:
        from app.services.score_batch import (
            ITEM_CONFIRMED,
            ITEM_FROZEN,
            ITEM_SKIPPED,
            ScoreBatchService,
        )

        batch = ScoreBatchService().latest_batch_for_round(event_name, round_name)
        if batch is None:
            return None, f"赛事「{event_name}」轮次「{round_name}」尚无批次确认回执，请先办理成绩批量确认"

        usable_items = [
            i for i in batch["回执条目"]
            if i["条目状态"] in (ITEM_CONFIRMED, ITEM_SKIPPED)
        ]
        blocked_items = [i for i in batch["回执条目"] if i["条目状态"] == ITEM_FROZEN]
        pending_items = [i for i in batch["回执条目"] if i["条目状态"] == ITEM_PENDING]

        # 以本轮回执覆盖的队伍为边界，保证晋级办理只作用于明确选中的这一轮。
        round_teams = sorted({str(i["队伍名称"]) for i in batch["回执条目"]})
        blocked_teams = {str(i["队伍名称"]) for i in blocked_items}
        pending_teams = {str(i["队伍名称"]) for i in pending_items}

        # 可用分数按队伍汇总（仅已确认 / 幂等跳过的成绩）
        usable_by_team: dict[str, dict[str, Any]] = {}
        for item in usable_items:
            team = str(item["队伍名称"])
            bucket = usable_by_team.setdefault(
                team, {"队伍名称": team, "可用分数": 0, "成绩条数": 0, "赛程": []}
            )
            try:
                bucket["可用分数"] += int(item.get("得分值", 0))
            except (TypeError, ValueError):
                pass
            bucket["成绩条数"] += 1
            if item.get("对阵双方"):
                bucket["赛程"].append(item["对阵双方"])

        rankings = [
            r for r in store.rows("ranking")
            if str(r.get("关联赛事", "")) == event_name
            and str(r.get("队伍名称", "")) in round_teams
        ]
        ranking_by_team = {str(r.get("队伍名称", "")): r for r in rankings}

        eligible: list[dict[str, Any]] = []
        blocked_qualification: list[dict[str, Any]] = []
        waiting: list[dict[str, Any]] = []
        for team in round_teams:
            ranking = ranking_by_team.get(team)
            ranking_id = ranking.get("id") if ranking else None
            current_total = ranking.get("总积分", "") if ranking else ""
            if team in blocked_teams:
                blocked_qualification.append({
                    "排名id": ranking_id,
                    "队伍名称": team,
                    "当前总积分": current_total,
                    "阻断原因": "存在受理中申诉，相关场次成绩冻结，待裁分数不能作为晋级依据",
                    "关联申诉": next(
                        (i.get("关联申诉", []) for i in blocked_items if str(i["队伍名称"]) == team),
                        [],
                    ),
                })
            elif team in pending_teams:
                waiting.append({
                    "排名id": ranking_id,
                    "队伍名称": team,
                    "当前总积分": current_total,
                    "阻断原因": "本轮仍有成绩处于待处理，批次中断后需先续做完成",
                })
            else:
                summary = usable_by_team.get(team, {"可用分数": 0, "成绩条数": 0})
                eligible.append({
                    "排名id": ranking_id,
                    "队伍名称": team,
                    "当前总积分": current_total,
                    "本轮可用分数": summary["可用分数"],
                    "已确认成绩条数": summary["成绩条数"],
                })

        result = {
            "关联赛事": event_name,
            "轮次": round_name,
            "批次id": batch.get("id"),
            "批次状态": batch.get("批次状态"),
            "本轮涉及队伍": round_teams,
            "可用分数": list(usable_by_team.values()),
            "受申诉影响资格": blocked_qualification,
            "待处理资格": waiting,
            "待处理成绩": [
                {"成绩id": i["成绩id"], "队伍名称": i["队伍名称"]} for i in pending_items
            ],
            "可晋级队伍": [e["队伍名称"] for e in eligible],
            "受限队伍": sorted(blocked_teams),
        }
        message = (
            f"赛事「{event_name}」轮次「{round_name}」晋级校验："
            f"可晋级 {len(eligible)} 支，受申诉影响资格 {len(blocked_teams)} 支，"
            f"待处理 {len(waiting)} 支，待处理成绩 {len(pending_items)} 条"
        )
        return result, message

    # ─────────────────────────────────────────
    # 晋级确认：只确认资格可用的队伍排名，受限 / 待处理队伍保持原状
    # ─────────────────────────────────────────
    def confirm_round_promotion(
        self, event_name: str, round_name: str
    ) -> tuple[dict[str, Any] | None, str]:
        review, message = self.review_round_promotion(event_name, round_name)
        if review is None:
            return None, message

        confirmed: list[str] = []
        refused: list[str] = []
        for team in review["可晋级队伍"]:
            ranking = next(
                (r for r in store.rows("ranking")
                 if str(r.get("关联赛事", "")) == event_name
                 and str(r.get("队伍名称", "")) == team),
                None,
            )
            if ranking is None:
                continue
            entry, ok_msg = self.run_action(int(ranking["id"]), "确认排名")
            if entry is not None and entry.get("status") == "已确认":
                confirmed.append(team)
            else:
                refused.append(f"{team}（{ok_msg}）")

        for item in review["受申诉影响资格"]:
            refused.append(f"{item['队伍名称']}（申诉冻结，未写入已确认排名）")
        for item in review["待处理资格"]:
            refused.append(f"{item['队伍名称']}（成绩待处理，未写入已确认排名）")

        result = {
            "关联赛事": event_name,
            "轮次": round_name,
            "批次id": review["批次id"],
            "已确认晋级": confirmed,
            "未确认队伍": refused,
        }
        summary = (
            f"晋级确认完成：已确认 {len(confirmed)} 支队伍，"
            f"受申诉/待处理未确认 {len(refused)} 支；待裁分数未写入已确认结果"
        )
        return result, summary
