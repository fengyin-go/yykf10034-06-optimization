"""成绩单轮次批量确认 → 排名晋级 的端到端领域测试。

覆盖需求约束：
  1. 按「赛事 + 轮次」圈定一轮（含甲、乙两组两场比赛），一次办理只作用于选中轮次，
     同队伍在其他轮次的成绩照旧。
  2. 批次确认回执逐条核对，且关联到实际比赛（赛程 id / 对阵）。
  3. 首场送出有效成绩后受理第二场申诉：被冻结场次的待裁分数不得确认、不得入榜。
  4. 整批中断后重试：已生效条目不重复确认、不重复累计积分，重开能找回两场当前状态。
  5. 排名晋级前读取该轮回执，分开校验可用分数与受申诉影响资格，受限队伍不写入已确认排名。
"""
from __future__ import annotations

import pytest

from app.services.cross_module import is_schedule_frozen, resolve_schedule
from app.services.protest import ProtestService
from app.services.ranking import RankingService
from app.services.score import ScoreService
from app.services.score_batch import (
    ITEM_CONFIRMED,
    ITEM_FROZEN,
    ITEM_PENDING,
    ITEM_SKIPPED,
    ScoreBatchService,
)
from app.store import store

EVENT = "2026城市篮球联赛"
ROUND1 = "小组赛第1轮"   # 含赛程 10（甲组首场）、11（乙组次场）
ROUND2 = "小组赛第2轮"   # 赛程 12，同队伍其他轮次
ROUND1_SCORE_IDS = (11, 12, 13, 14)
ROUND2_SCORE_ID = 15
LEAGUE_RANKING_IDS = (11, 12, 13, 14)
LEAGUE_PROTEST_ID = 10


@pytest.fixture
def reset_league():
    """每个用例前把联赛相关数据恢复到初始待确认状态，并清空批次回执。"""
    initial_scores = {
        11: ("10", "东海龙队", "82"),
        12: ("10", "西部狼队", "76"),
        13: ("11", "南方鹰队", "69"),
        14: ("11", "中原虎队", "71"),
        15: ("12", "东海龙队", "88"),
    }
    for sid, (schedule_ref, team, value) in initial_scores.items():
        score = store.find("score", sid)
        assert score is not None, f"缺少联赛成绩 {sid}"
        score.update({
            "关联赛程": schedule_ref,
            "队伍名称": team,
            "得分值": value,
            "status": "待确认",
            "确认状态": "待确认",
            "abnormal": False,
            "pending": True,
            "备注说明": f"reset-{sid}",
        })
        score.pop("积分已入榜", None)

    for rid in LEAGUE_RANKING_IDS:
        ranking = store.find("ranking", rid)
        assert ranking is not None, f"缺少联赛排名 {rid}"
        ranking.update({
            "总积分": "0", "胜场数": "0", "净胜分": "0", "排名": "",
            "status": "待确认", "abnormal": False, "pending": True,
        })

    protest = store.find("protest", LEAGUE_PROTEST_ID)
    assert protest is not None
    protest.update({"status": "待受理", "裁决结果": "", "裁决时间": "",
                    "abnormal": False, "pending": True})

    # 清空批次回执，保证批次 id 从 1 开始
    store.rows("score_batch").clear()
    yield


def _ranking_total(rid: int) -> int:
    return int(store.find("ranking", rid)["总积分"])


def _items_by_status(batch: dict) -> dict[str, list]:
    grouped: dict[str, list] = {}
    for item in batch["回执条目"]:
        grouped.setdefault(item["条目状态"], []).append(item)
    return grouped


class TestRoundScoping:
    """规则：一次办理只处理明确选中的一轮，回执关联实际比赛。"""

    def test_batch_covers_both_matches_in_round(self, reset_league):
        batch, msg = ScoreBatchService().create_batch(EVENT, ROUND1)
        assert batch is not None
        # 同一轮含甲、乙两组两场比赛、四条成绩
        assert sorted(batch["赛程ids"]) == [10, 11]
        assert sorted(batch["成绩ids"]) == [11, 12, 13, 14]
        assert all(item["条目状态"] == ITEM_PENDING for item in batch["回执条目"])

    def test_receipt_items_link_to_real_match(self, reset_league):
        batch, _ = ScoreBatchService().create_batch(EVENT, ROUND1)
        by_schedule = {item["赛程id"]: item for item in batch["回执条目"]}
        assert by_schedule[10]["对阵双方"] == "东海龙队 vs 西部狼队"
        assert by_schedule[11]["对阵双方"] == "南方鹰队 vs 中原虎队"

    def test_unknown_round_returns_error(self, reset_league):
        batch, msg = ScoreBatchService().create_batch(EVENT, "不存在的轮次")
        assert batch is None
        assert "没有可办理的赛程" in msg

    def test_other_round_same_team_scores_untouched(self, reset_league):
        """办理第1轮时，东海龙队在第2轮的成绩（score 15）必须照旧不动。"""
        sb = ScoreBatchService()
        batch, _ = sb.create_batch(EVENT, ROUND1)
        sb.process_batch(batch["id"])
        # 第2轮成绩仍待确认，其 88 分未计入东海龙队
        assert store.find("score", ROUND2_SCORE_ID)["status"] == "待确认"
        assert _ranking_total(11) == 82  # 只含第1轮的 82，不含第2轮的 88


class TestProtestFreeze:
    """规则：首场有效成绩送出后受理第二场申诉，冻结场次不得成为晋级确认依据。"""

    def test_singular_confirm_blocked_when_frozen(self, reset_league):
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")
        assert is_schedule_frozen(11)
        entry, msg = ScoreService().run_action(13, "确认成绩")
        assert entry is None
        assert "冻结" in msg
        assert store.find("score", 13)["status"] == "已争议"

    def test_narrative_first_match_then_second_protest(self, reset_league):
        sb = ScoreBatchService()

        # ① 首场（赛程10）送出有效成绩：先确认两条
        for sid in (11, 12):
            entry, _ = ScoreService().run_action(sid, "确认成绩")
            assert entry is not None and entry["status"] == "已确认"
        assert _ranking_total(11) == 82 and _ranking_total(12) == 76

        # ② 受理第二场（赛程11）申诉，冻结其成绩
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")

        # ③ 圈定整轮并办理：首场已生效→幂等跳过，次场→申诉冻结
        batch, _ = sb.create_batch(EVENT, ROUND1)
        result, summary = sb.process_batch(batch["id"])
        grouped = _items_by_status(result)
        assert {i["成绩id"] for i in grouped[ITEM_SKIPPED]} == {11, 12}
        assert {i["成绩id"] for i in grouped[ITEM_FROZEN]} == {13, 14}
        assert result["批次状态"] == "处理中断"
        assert result["abnormal"] is True

        # 待裁分数没有写入已确认结果，也没有计入排名
        assert store.find("score", 13)["status"] == "已争议"
        assert store.find("score", 14).get("积分已入榜") is not True
        assert _ranking_total(13) == 0 and _ranking_total(14) == 0
        assert "未写入已确认结果" in summary

    def test_frozen_items_carry_protest_reference(self, reset_league):
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")
        batch, _ = ScoreBatchService().create_batch(EVENT, ROUND1)
        frozen = [i for i in batch["回执条目"] if i["赛程id"] == 11]
        assert frozen and all(LEAGUE_PROTEST_ID in i["关联申诉"] for i in frozen)


class TestIdempotentRetry:
    """规则：批次中断重试，已生效条目不重复入榜，重开能找回两场状态。"""

    def test_retry_does_not_double_count(self, reset_league):
        sb = ScoreBatchService()
        batch, _ = sb.create_batch(EVENT, ROUND1)
        sb.process_batch(batch["id"])  # 无申诉，四条全部确认
        totals = {rid: _ranking_total(rid) for rid in LEAGUE_RANKING_IDS}

        reopened, _ = sb.reopen_batch(batch["id"])
        assert all(i["入榜标记"] is True for i in reopened["回执条目"])
        sb.process_batch(batch["id"])  # 重试
        assert {rid: _ranking_total(rid) for rid in LEAGUE_RANKING_IDS} == totals
        # 东海龙 82 不会因重试翻倍
        assert _ranking_total(11) == 82

    def test_reopen_shows_two_matches_status(self, reset_league):
        """重开同一批次能同时看到首场已确认、次场冻结两场状态。"""
        sb = ScoreBatchService()
        for sid in (11, 12):
            ScoreService().run_action(sid, "确认成绩")
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")
        batch, _ = sb.create_batch(EVENT, ROUND1)
        sb.process_batch(batch["id"])

        reopened, msg = sb.reopen_batch(batch["id"])
        statuses_by_schedule: dict[int, set] = {}
        for item in reopened["回执条目"]:
            statuses_by_schedule.setdefault(item["赛程id"], set()).add(item["条目状态"])
        # 赛程10（首场）两条均已生效；赛程11（次场）两条仍冻结
        assert statuses_by_schedule[10] <= {ITEM_CONFIRMED, ITEM_SKIPPED}
        assert statuses_by_schedule[11] == {ITEM_FROZEN}
        assert set(statuses_by_schedule) == {10, 11}
        assert "续做" in msg

    def test_resume_after_protest_verdict_no_double_count(self, reset_league):
        sb = ScoreBatchService()
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")
        batch, _ = sb.create_batch(EVENT, ROUND1)
        sb.process_batch(batch["id"])

        # 裁决后申诉不再有效，场次解冻
        protest = store.find("protest", LEAGUE_PROTEST_ID)
        protest["裁决结果"] = "改判：南方鹰队得分70，中原虎队得分72"
        ProtestService().run_action(LEAGUE_PROTEST_ID, "宣布裁决")
        assert not is_schedule_frozen(11)

        result, _ = sb.process_batch(batch["id"])
        assert all(i["条目状态"] != ITEM_FROZEN for i in result["回执条目"])
        totals = {rid: _ranking_total(rid) for rid in LEAGUE_RANKING_IDS}
        sb.process_batch(batch["id"])  # 再次重试，积分保持稳定
        assert {rid: _ranking_total(rid) for rid in LEAGUE_RANKING_IDS} == totals


class TestPromotionReview:
    """规则：晋级前读取回执，分开校验可用分数与受申诉影响资格。"""

    def test_review_separates_usable_and_blocked(self, reset_league):
        sb = ScoreBatchService()
        for sid in (11, 12):
            ScoreService().run_action(sid, "确认成绩")
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")
        batch, _ = sb.create_batch(EVENT, ROUND1)
        sb.process_batch(batch["id"])

        review, _ = RankingService().review_round_promotion(EVENT, ROUND1)
        assert set(review["可晋级队伍"]) == {"东海龙队", "西部狼队"}
        assert set(review["受限队伍"]) == {"南方鹰队", "中原虎队"}
        usable = {u["队伍名称"]: u["可用分数"] for u in review["可用分数"]}
        assert usable == {"东海龙队": 82, "西部狼队": 76}
        assert len(review["受申诉影响资格"]) == 2

    def test_review_without_batch_returns_error(self, reset_league):
        review, msg = RankingService().review_round_promotion(EVENT, ROUND1)
        assert review is None
        assert "批次确认回执" in msg

    def test_review_scoped_to_round_teams(self, reset_league):
        sb = ScoreBatchService()
        batch, _ = sb.create_batch(EVENT, ROUND1)
        sb.process_batch(batch["id"])
        review, _ = RankingService().review_round_promotion(EVENT, ROUND1)
        assert set(review["本轮涉及队伍"]) == {
            "东海龙队", "西部狼队", "南方鹰队", "中原虎队",
        }


class TestPromotionConfirm:
    """规则：确认依赖第二场的晋级名单时，待裁分数不得写入已确认结果。"""

    def test_confirm_eligible_keeps_blocked_pending(self, reset_league):
        sb = ScoreBatchService()
        for sid in (11, 12):
            ScoreService().run_action(sid, "确认成绩")
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")
        batch, _ = sb.create_batch(EVENT, ROUND1)
        sb.process_batch(batch["id"])

        result, summary = RankingService().confirm_round_promotion(EVENT, ROUND1)
        assert set(result["已确认晋级"]) == {"东海龙队", "西部狼队"}
        # 次场两队仍待确认，待裁分数未写入
        assert store.find("ranking", 13)["status"] == "待确认"
        assert store.find("ranking", 14)["status"] == "待确认"
        assert any("申诉冻结" in r for r in result["未确认队伍"])
        assert "待裁分数未写入已确认结果" in summary

    def test_singular_ranking_confirm_blocked_by_freeze(self, reset_league):
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")
        entry, msg = RankingService().run_action(13, "确认排名")
        assert entry is None
        assert "申诉" in msg
        assert store.find("ranking", 13)["status"] == "待确认"


class TestCrossModuleHelpers:
    """辅助解析函数的基本契约。"""

    def test_resolve_schedule_by_id(self, reset_league):
        schedule = resolve_schedule(store.find("score", 11))
        assert schedule is not None and schedule["id"] == 10

    def test_active_protest_only_when_accepting(self, reset_league):
        assert is_schedule_frozen(11) is False
        ProtestService().run_action(LEAGUE_PROTEST_ID, "受理申诉")
        assert is_schedule_frozen(11) is True
