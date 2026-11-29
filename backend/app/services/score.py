"""成绩登记领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。
跨模块联动：确认成绩后自动重新计算排名统计的总积分。
领域约束：同一场比赛存在有效（受理中）申诉时，成绩被冻结，不得确认入榜。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class ScoreService(BaseModuleService):
    MODULE = "score"
    ENTITY = "成绩单"
    OPERATION_TERM = "确认成绩"
    LIST_FIELDS = ["关联赛程", "队伍名称", "得分项", "得分值", "登记时间", "登记人员", "确认状态", "备注说明"]
    REQUIRED_FIELDS = ["关联赛程", "队伍名称", "得分项"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已争议"]
    ACTION_RULES = {"确认成绩": "已确认", "修正成绩": "待确认", "发起争议": "已争议"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 领域约束：有效申诉冻结期间，该场任何成绩都不能确认成为晋级依据。
        if action == "确认成绩":
            blocked = self._blocked_by_active_protest(entry_id)
            if blocked is not None:
                return None, blocked

        entry, message = super().run_action(entry_id, action)
        if entry is None:
            return entry, message
        # 跨模块联动：确认成绩 → 重新计算排名总积分
        if action == "确认成绩":
            from app.services.cross_module import on_score_confirmed
            cross_logs = on_score_confirmed(entry)
            if cross_logs:
                message += " | " + "；".join(cross_logs)
        return entry, message

    def _blocked_by_active_protest(self, entry_id: int) -> str | None:
        """若成绩单所属赛程存在受理中的申诉，返回拦截说明；否则返回 None。"""
        from app.services.cross_module import (
            active_protests_for_schedule,
            resolve_schedule,
        )
        entry = self.get_entry(entry_id)
        if entry is None:
            return None
        schedule = resolve_schedule(entry)
        if schedule is None:
            return None
        protests = active_protests_for_schedule(schedule["id"])
        if not protests:
            return None
        ids = "、".join(str(p.get("id", "")) for p in protests)
        return (
            f"成绩单 {entry_id} 所属赛程「{schedule.get('对阵双方', schedule['id'])}」"
            f"存在受理中的申诉（申诉单 {ids}），成绩已冻结，不得确认作为晋级依据"
        )
