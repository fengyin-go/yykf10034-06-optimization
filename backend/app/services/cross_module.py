"""跨模块编排服务：处理业务模块间的联动逻辑。

每条规则实现一个明确的跨模块语义，例如：
  - schedule 确认后自动更新 ranking 的参赛场次
  - score 确认后自动重新计算 ranking 的总积分
  - protest 受理后自动冻结 score 的确认状态
  - protest 裁决改判后自动修正 score 和 ranking
  - team_checkin 确认后自动同步 team 的审核状态
  - venue 预定后自动校验 schedule 的场地冲突
  - doping 异常时自动冻结 ranking
"""
from __future__ import annotations

from typing import Any

from app.store import store


def _update_entry(module: str, entry_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
    """直接更新指定模块的条目字段（跨模块写操作工具）。"""
    entry = store.find(module, entry_id)
    if entry is None:
        return None
    entry.update(updates)
    return entry


def _find_entries_by_field(module: str, field: str, value: str) -> list[dict[str, Any]]:
    """按字段值查找条目。"""
    rows = store.rows(module)
    return [row for row in rows if str(row.get(field, "")) == value]


def _find_entries_like(module: str, field: str, value: str) -> list[dict[str, Any]]:
    """按字段值模糊查找条目。"""
    rows = store.rows(module)
    return [row for row in rows if value.casefold() in str(row.get(field, "")).casefold()]


# ─────────────────────────────────────────────
# 共享判定：赛程 / 成绩 / 申诉 之间的关联解析
# 成绩的「关联赛程」既可能是赛程 id，也可能是对阵/赛事/轮次名称，
# 统一在此解析，批量确认与晋级校验都复用同一套口径。
# ─────────────────────────────────────────────
def resolve_schedule(score_entry: dict[str, Any]) -> dict[str, Any] | None:
    """根据成绩单的「关联赛程」反查赛程单（优先按 id 精确匹配）。"""
    ref = str(score_entry.get("关联赛程", "")).strip()
    if not ref:
        return None
    for schedule in store.rows("schedule"):
        if str(schedule.get("id", "")) == ref:
            return schedule
    for schedule in store.rows("schedule"):
        if (ref.casefold() in str(schedule.get("对阵双方", "")).casefold()
                or ref.casefold() in str(schedule.get("关联赛事", "")).casefold()
                or ref.casefold() in str(schedule.get("轮次", "")).casefold()):
            return schedule
    return None


def scores_for_schedule(schedule_id: int | str) -> list[dict[str, Any]]:
    """返回挂在指定赛程下的全部成绩单。"""
    target = str(schedule_id)
    result: list[dict[str, Any]] = []
    for score in store.rows("score"):
        schedule = resolve_schedule(score)
        if schedule is not None and str(schedule.get("id", "")) == target:
            result.append(score)
    return result


def active_protests_for_schedule(schedule_id: int | str) -> list[dict[str, Any]]:
    """返回指定赛程下仍有效的申诉（受理中即冻结；已裁决不再阻断晋级）。"""
    target = str(schedule_id)
    active: list[dict[str, Any]] = []
    for protest in store.rows("protest"):
        if protest.get("status") != "受理中":
            continue
        ref = str(protest.get("关联赛程", "")).strip()
        if ref == target:
            active.append(protest)
            continue
        schedule = store.find("schedule", int(target)) if target.isdigit() else None
        if schedule is not None and (
            ref == str(schedule.get("对阵双方", ""))
            or ref.casefold() in str(schedule.get("对阵双方", "")).casefold()
        ):
            active.append(protest)
    return active


def is_schedule_frozen(schedule_id: int | str) -> bool:
    """该场比赛当前是否存在有效申诉冻结。"""
    return bool(active_protests_for_schedule(schedule_id))


def freeze_scores_for_schedule(schedule_id: int | str, reason: str) -> list[dict[str, Any]]:
    """冻结指定赛程下的全部成绩单，返回被冻结的条目。"""
    frozen: list[dict[str, Any]] = []
    for score in scores_for_schedule(schedule_id):
        score["确认状态"] = "已争议"
        score["status"] = "已争议"
        score["abnormal"] = True
        score["pending"] = True
        note = str(score.get("备注说明", ""))
        tag = f"申诉冻结 - {reason}"
        if tag not in note:
            score["备注说明"] = f"{note}；{tag}" if note else tag
        frozen.append(score)
    return frozen


# ─────────────────────────────────────────────
# 规则 1：schedule 确认赛程 → 更新 ranking 参赛场次
# 逻辑：schedule 确认后，找到关联赛事下的同队伍 ranking 记录，
#       将对应队伍的胜场数 +1（表示一场比赛已确认）。
# ─────────────────────────────────────────────
def on_schedule_confirmed(schedule_entry: dict[str, Any]) -> list[str]:
    """赛程已确认 → 更新对应排名统计的参赛场次。"""
    logs: list[str] = []
    event_name = str(schedule_entry.get("关联赛事", ""))
    teams_str = str(schedule_entry.get("对阵双方", ""))
    if not event_name or not teams_str:
        return logs

    # 解析对阵双方（格式：队伍A vs 队伍B）
    teams = [t.strip() for t in teams_str.split("vs") if t.strip()]

    for team_name in teams:
        rankings = store.rows("ranking")
        for ranking in rankings:
            if (str(ranking.get("关联赛事", "")) == event_name
                    and team_name.casefold() in str(ranking.get("队伍名称", "")).casefold()):
                current_wins = try_int(ranking.get("胜场数", 0))
                ranking["胜场数"] = str(current_wins + 1)
                ranking["统计时间"] = str(schedule_entry.get("比赛日期", ""))
                ranking["pending"] = True
                logs.append(
                    f"[schedule→ranking] 队伍「{team_name}」在赛事「{event_name}」"
                    f" 胜场数更新为 {current_wins + 1}"
                )
    return logs


# ─────────────────────────────────────────────
# 规则 2：score 确认成绩 → 重新计算 ranking 总积分
# 逻辑：score 确认后，将得分值累加到关联队伍的 ranking 总积分中。
# ─────────────────────────────────────────────
def try_int(value: Any) -> int:
    """安全转换为 int。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def on_score_confirmed(score_entry: dict[str, Any]) -> list[str]:
    """成绩确认 → 重新计算排名统计的总积分。"""
    logs: list[str] = []
    team_name = str(score_entry.get("队伍名称", ""))
    score_value = try_int(score_entry.get("得分值", 0))
    if not team_name:
        return logs

    # 幂等防护：同一条成绩只能入榜一次，批次中断重试时不得重复累计积分。
    if score_entry.get("积分已入榜"):
        logs.append(
            f"[score→ranking] 成绩单 {score_entry.get('id', '')}（队伍「{team_name}」）"
            "此前已计入排名，本次跳过避免重复入榜"
        )
        return logs

    # 从关联赛程中找到对应赛事（优先按赛程 id 精确解析）
    schedule = resolve_schedule(score_entry)
    event_name = str(schedule.get("关联赛事", "")) if schedule is not None else ""
    schedule_ref = str(score_entry.get("关联赛程", ""))
    if not event_name:
        # 如果没有找到精确匹配，尝试用 schedule_ref 本身作为 event 名称
        events = store.rows("event")
        for e in events:
            if schedule_ref.casefold() in str(e.get("赛事名称", "")).casefold():
                event_name = schedule_ref
                break
    if not event_name:
        event_name = schedule_ref

    counted = False
    rankings = store.rows("ranking")
    for ranking in rankings:
        # 首先尝试完全匹配（event_name + team_name）
        if (team_name.casefold() in str(ranking.get("队伍名称", "")).casefold()
                and str(ranking.get("关联赛事", "")) == event_name):
            current_score = try_int(ranking.get("总积分", 0))
            ranking["总积分"] = str(current_score + score_value)
            ranking["统计时间"] = str(score_entry.get("登记时间", ""))
            ranking["pending"] = True
            counted = True
            logs.append(
                f"[score→ranking] 队伍「{team_name}」总积分从 {current_score} 更新为 {current_score + score_value}"
            )
            continue
        # 放宽条件：只要队伍名称匹配（因为可能跨赛事）
        if team_name.casefold() in str(ranking.get("队伍名称", "")).casefold():
            current_score = try_int(ranking.get("总积分", 0))
            ranking["总积分"] = str(current_score + score_value)
            ranking["统计时间"] = str(score_entry.get("登记时间", ""))
            ranking["pending"] = True
            counted = True
            logs.append(
                f"[score→ranking(宽匹配)] 队伍「{team_name}」总积分从 {current_score} 更新为 {current_score + score_value}"
            )

    # 实际写入排名后打上入榜标记，作为重试去重的依据。
    if counted:
        score_entry["积分已入榜"] = True
    return logs


# ─────────────────────────────────────────────
# 规则 3：protest 受理申诉 → 冻结对应 score 的确认状态
# 逻辑：protest 受理后，将关联赛程下的 score 条目状态改为"已争议"、设置 abnormal=True。
# ─────────────────────────────────────────────
def on_protest_accepted(protest_entry: dict[str, Any]) -> list[str]:
    """申诉受理 → 冻结关联成绩单的确认状态。"""
    logs: list[str] = []
    schedule_name = str(protest_entry.get("关联赛程", ""))
    protest_team = str(protest_entry.get("申诉队伍", ""))

    # 优先按赛程 id 精确解析，兼容历史按对阵/名称登记的数据。
    schedule_id: str | None = None
    if schedule_name.isdigit() and store.find("schedule", int(schedule_name)) is not None:
        schedule_id = schedule_name
    else:
        for schedule in store.rows("schedule"):
            if (schedule_name == str(schedule.get("对阵双方", ""))
                    or schedule_name.casefold() in str(schedule.get("对阵双方", "")).casefold()):
                schedule_id = str(schedule.get("id", ""))
                break

    if schedule_id is None:
        # 回退到旧的按名称直接匹配逻辑，避免破坏既有样例数据。
        for score in store.rows("score"):
            if str(score.get("关联赛程", "")) == schedule_name:
                score["确认状态"] = "已争议"
                score["status"] = "已争议"
                score["abnormal"] = True
                score["pending"] = True
                score["备注说明"] = f"申诉冻结 - 申诉队伍：{protest_team}"
                logs.append(
                    f"[protest→score] 成绩单 {score['id']}（赛程「{schedule_name}」）已冻结"
                )
        return logs

    frozen = freeze_scores_for_schedule(
        schedule_id, f"申诉队伍：{protest_team}；申诉单 {protest_entry.get('id', '')}"
    )
    for score in frozen:
        logs.append(
            f"[protest→score] 成绩单 {score['id']}（赛程「{schedule_name}」）已冻结"
        )
    return logs


# ─────────────────────────────────────────────
# 规则 4：protest 裁决改判 → 修正 score 和 ranking
# 逻辑：protest 裁决为"改判"后，将关联 score 修正为修正后值，
#       并重新计算 ranking 总积分（先扣除原分值再加新分值）。
# ─────────────────────────────────────────────
def on_protest_verdict_changed(protest_entry: dict[str, Any]) -> list[str]:
    """申诉裁决改判 → 修正成绩单和排名统计。"""
    logs: list[str] = []
    verdict = str(protest_entry.get("裁决结果", ""))
    if "改判" not in verdict:
        logs.append(f"[protest→score+ranking] 裁决结果「{verdict}」非改判，跳过修正")
        return logs

    schedule_name = str(protest_entry.get("关联赛程", ""))
    # 解析裁决结果获取修正后的分数（格式：队伍A得分X, 队伍B得分Y 或类似）
    scores = store.rows("score")
    for score in scores:
        if str(score.get("关联赛程", "")) == schedule_name:
            old_score = str(score.get("得分值", ""))
            # 尝试编辑新的得分值
            score["得分值"] = str(protest_entry.get("裁决结果", ""))
            score["确认状态"] = "已确认"
            score["status"] = "已确认"
            score["abnormal"] = False
            score["pending"] = False
            score["备注说明"] = f"申诉改判后重新确认 - 原分：{old_score}"
            logs.append(
                f"[protest→score] 成绩单 {score['id']} 已修正，原分：{old_score}"
            )

    # 重新计算 ranking
    logs.append("[protest→ranking] 触发排名重新计算")
    recalculate_ranking_for_schedule(schedule_name, logs)
    return logs


# ─────────────────────────────────────────────
# 规则 5：team_checkin 确认报到 → 更新 team 审核状态
# 逻辑：队伍报到确认后，将对应队伍的审核状态更新为"资格通过"。
# ─────────────────────────────────────────────
def on_team_checkin_confirmed(checkin_entry: dict[str, Any]) -> list[str]:
    """队伍报到确认 → 更新参赛队伍的签到状态。"""
    logs: list[str] = []
    team_name = str(checkin_entry.get("队伍名称", ""))

    teams = store.rows("team")
    for team in teams:
        if team_name.casefold() in str(team.get("队伍名称", "")).casefold():
            old_status = team.get("审核状态", "")
            team["审核状态"] = "资格通过"
            team["status"] = "资格通过"
            team["pending"] = False
            logs.append(
                f"[team_checkin→team] 队伍「{team_name}」审核状态从「{old_status}」更新为「资格通过」"
            )
    if not logs:
        logs.append(f"[team_checkin→team] 未找到队伍「{team_name}」的参赛记录")
    return logs


# ─────────────────────────────────────────────
# 规则 6：venue 预定场地 → 检查 schedule 场地冲突
# 逻辑：venue 预定后，检查 schedule 中同一日期同一场地的冲突。
# ─────────────────────────────────────────────
def on_venue_booked(venue_entry: dict[str, Any]) -> list[str]:
    """场地预定 → 检查赛程编排的场地冲突。"""
    logs: list[str] = []
    venue_name = str(venue_entry.get("场地名称", ""))
    booking_date = str(venue_entry.get("预定日期", ""))

    conflicts: list[str] = []
    schedules = store.rows("schedule")
    for s in schedules:
        s_venue = str(s.get("比赛场地", ""))
        s_date = str(s.get("比赛日期", ""))
        if venue_name.casefold() in s_venue.casefold() and booking_date == s_date:
            conflicts.append(f"赛程单 {s['id']}（{s.get('对阵双方', '')}）")
            s["abnormal"] = True
            s["备注说明"] = f"场地冲突警告：场地「{venue_name}」在 {booking_date} 被预定"

    if conflicts:
        logs.append(
            f"[venue→schedule] 场地「{venue_name}」在 {booking_date} 存在 {len(conflicts)} 个冲突："
            + "；".join(conflicts)
        )
    else:
        logs.append(
            f"[venue→schedule] 场地「{venue_name}」在 {booking_date} 无赛程冲突"
        )
    return logs


# ─────────────────────────────────────────────
# 规则 7：doping 检测结果异常 → 冻结 ranking
# 逻辑：doping 结果为"异常/阳性"时，冻结合排名单。
# ─────────────────────────────────────────────
def on_doping_abnormal(doping_entry: dict[str, Any]) -> list[str]:
    """兴奋剂检测异常 → 冻结排名统计。"""
    logs: list[str] = []
    team_name = str(doping_entry.get("受检队伍", ""))
    result = str(doping_entry.get("检测结果", ""))

    # 检测结果包含"异常"、"阳性"、"违禁"等关键词时触发
    abnormal_keywords = ["异常", "阳性", "违禁", "abnormal", "positive"]
    is_abnormal = any(kw.casefold() in result.casefold() for kw in abnormal_keywords)

    if not is_abnormal:
        logs.append(f"[doping→ranking] 检测结果「{result}」非异常，跳过排名冻结")
        return logs

    rankings = store.rows("ranking")
    for ranking in rankings:
        if team_name.casefold() in str(ranking.get("队伍名称", "")).casefold():
            old_status = ranking.get("status", "")
            ranking["status"] = "待确认"
            ranking["abnormal"] = True
            ranking["pending"] = True
            ranking["备注说明"] = f"兴奋剂检测异常冻结 - 检测单：{doping_entry.get('样本编号', '')}"
            logs.append(
                f"[doping→ranking] 队伍「{team_name}」排名已冻结（原状态：{old_status}）"
            )
    if not logs:
        logs.append(f"[doping→ranking] 未找到队伍「{team_name}」的排名记录")
    return logs


# ─────────────────────────────────────────────
# 辅助：重新计算排名（供 protest 裁决使用）
# ─────────────────────────────────────────────
def recalculate_ranking_for_schedule(schedule_name: str, logs: list[str]) -> None:
    """针对某一赛程，根据其所有已确认 score 重新计算 ranking。"""
    scores = store.rows("score")
    schedules = store.rows("schedule")

    event_name = schedule_name
    for s in schedules:
        if str(s.get("id", "")) == schedule_name or str(s.get("对阵双方", "")) == schedule_name:
            event_name = str(s.get("关联赛事", ""))
            break

    # 按队伍汇总成绩
    team_scores: dict[str, dict[str, int]] = {}
    for score in scores:
        if str(score.get("关联赛程", "")) == schedule_name and score.get("status") == "已确认":
            team = str(score.get("队伍名称", ""))
            val = try_int(score.get("得分值", 0))
            if team not in team_scores:
                team_scores[team] = {"total": 0, "wins": 0}
            team_scores[team]["total"] += val

    rankings = store.rows("ranking")
    for ranking in rankings:
        team = str(ranking.get("队伍名称", ""))
        if team in team_scores and str(ranking.get("关联赛事", "")) == event_name:
            ranking["总积分"] = str(team_scores[team]["total"])
            ranking["pending"] = True
            logs.append(f"[recalculate] 队伍「{team}」总积分已重算为 {team_scores[team]['total']}")


# ─────────────────────────────────────────────
# 跨模块快照：提供所有模块间联动状态视图
# ─────────────────────────────────────────────
def cross_module_snapshot() -> dict[str, Any]:
    """返回所有跨模块联动的当前状态概览。"""
    modules = [
        "schedule", "score", "ranking", "protest", "venue",
        "doping", "team_checkin", "team",
    ]

    result: dict[str, Any] = {
        "modules": {},
        "links": [],
    }

    for m in modules:
        rows = store.rows(m)
        abnormal_count = sum(1 for r in rows if r.get("abnormal"))
        result["modules"][m] = {
            "total": len(rows),
            "abnormal": abnormal_count,
        }

    # 检测跨模块关联链路
    protests = store.rows("protest")
    for p in protests:
        if p.get("status") in ("受理中", "已裁决"):
            schedule_name = str(p.get("关联赛程", ""))
            scores_frozen = sum(
                1 for s in store.rows("score")
                if str(s.get("关联赛程", "")) == schedule_name and s.get("abnormal")
            )
            if scores_frozen > 0:
                result["links"].append({
                    "from": "protest",
                    "to": "score",
                    "description": f"申诉单 {p['id']} 已冻结 {scores_frozen} 条成绩单",
                    "count": scores_frozen,
                })

    venues = store.rows("venue")
    for v in venues:
        if v.get("status") == "已预定":
            conflicts = sum(
                1 for s in store.rows("schedule")
                if str(v.get("场地名称", "")).casefold()
                in str(s.get("比赛场地", "")).casefold()
                and s.get("abnormal")
            )
            if conflicts > 0:
                result["links"].append({
                    "from": "venue",
                    "to": "schedule",
                    "description": f"场地「{v['场地名称']}」有 {conflicts} 个赛程冲突",
                    "count": conflicts,
                })

    dopings = store.rows("doping")
    for d in dopings:
        result_str = str(d.get("检测结果", ""))
        if any(k in result_str for k in ["异常", "阳性", "违禁"]):
            frozen_rankings = sum(
                1 for r in store.rows("ranking")
                if str(d.get("受检队伍", "")).casefold()
                in str(r.get("队伍名称", "")).casefold()
                and r.get("abnormal")
            )
            if frozen_rankings > 0:
                result["links"].append({
                    "from": "doping",
                    "to": "ranking",
                    "description": f"检测单 {d['id']}（{result_str}）冻结 {frozen_rankings} 条排名",
                    "count": frozen_rankings,
                })

    return result