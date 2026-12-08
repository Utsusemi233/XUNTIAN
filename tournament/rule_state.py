"""Fixed four-column state frequencies. No threshold search or future labels.

Replay appends only rule-state to existing questions; it never reissues questions
or rewrites the original three forecasters. Live publication uses the same class.
"""
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
import json
import math

from scoreboard import _instant, _metrics, _forecast

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / "env_features.parquet"
ID = "rule-state"
# Chosen before observing replay scores. Values are ratios, not percentages.
BINS = (("breadth", (.4, .6)), ("yesterday_limit_mean_return", (0.,)),
        ("max_height", (3.,)), ("turnover_change_5d", (0.,)))
DESCRIPTION = "四列固定联合档的已结算历史频率；空档退回同题型频率；概率限于0.02–0.98。"
P1_POLICY = (
    "11/30 P1 按总监督 #12：rule-*、ml-* 以历史回放成绩判断，前向只核对技能方向；"
    "llm-*、human-* 只用真实前向，同一 family 内合并全部题型计样本。"
    "状态题模型样本不足写‘样本不足’，不算失败，顺延至12/31。"
    "稳定胜过仍要求技能分>0、95%区间下限>0、配对N≥200；"
    "现行计分窗口仍为近40个结算交易日，未将全历史累计替代这一窗口。"
    "单个状态模板窗口最多40题，故其窗口样本仍不足；全历史成绩单列参考。"
    "11/6、11/9 P0 验收继续按原口径。"
)


def rows(db, sql, params=()):
    cursor = db.execute(sql, params)
    names = [x[0] for x in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


class Environment:
    def __init__(self, records):
        self.data = {str(row["date"]): row for row in records}

    @classmethod
    def read(cls, path=ENV_PATH):
        from env_features import read_env_features
        table = read_env_features(path)
        if table.date.duplicated().any():
            raise ValueError("环境表存在重复交易日")
        table = table.loc[:, ["date", "data_source", "source_observed_at", *[c for c, _ in BINS]]]
        table = table.rename(columns={"source_observed_at": "available_at"})
        return cls(table.to_dict("records"))

    def available(self, day, mode):
        row = self.data.get(day)
        at = _instant(row.get("available_at")) if row else None
        if at is None and row and mode == "replay" and row.get("data_source") == "daily_ohlc":
            # Explicit replay assumption; never write a fabricated receipt time.
            at = _instant(day + "T15:00:00+08:00")
        return at

    def cell(self, day, cutoff, mode="forward"):
        row = self.data.get(day)
        at = self.available(day, mode)
        cutoff = _instant(cutoff)
        if at is None or cutoff is None or at >= cutoff:
            return None
        result = []
        for column, edges in BINS:
            try:
                value = float(row.get(column))
            except (TypeError, ValueError):
                value = math.nan
            # Missing data is an explicit fixed bin, never a numeric zero.
            result.append("missing" if not math.isfinite(value) else bisect_left(edges, value))
        return tuple(result)


def state_questions(db, mode):
    modes = ("replay", "forward") if mode == "forward" else ("replay",)
    return rows(db, "SELECT mode,qid,day,created_at,template,status,outcome,resolved_at "
                "FROM questions WHERE family='state' AND mode IN (" +
                ",".join("?" for _ in modes) + ")", modes)


class StateHistory:
    def __init__(self, environment, mode="replay"):
        self.environment = environment
        self.mode = mode
        self.counts = defaultdict(lambda: [0, 0])

    def observe(self, question):
        key = self.environment.cell(question["day"], question["created_at"], question["mode"])
        if key is None:
            return
        for cell in (None, key):
            value = self.counts[(question["template"], cell)]
            value[0] += 1
            value[1] += question["outcome"]

    @classmethod
    def before(cls, db, mode, cutoff, environment):
        result = cls(environment, mode)
        cutoff = _instant(cutoff)
        for q in state_questions(db, mode):
            resolved, created = _instant(q["resolved_at"]), _instant(q["created_at"])
            if (q["status"] == "resolved" and q["outcome"] in (0, 1) and
                    created is not None and resolved is not None and created < resolved < cutoff):
                result.observe(q)
        return result

    def predict(self, template, day, cutoff):
        key = self.environment.cell(day, cutoff, self.mode)
        if key is None:
            return None
        n, yes = self.counts.get((template, key), (0, 0))
        level = "joint"
        if not n:
            n, yes = self.counts.get((template, None), (0, 0))
            level = "template"
        if not n:
            return None
        p = max(.02, min(.98, yes/n))
        assumed = self.mode == "replay" and _instant(self.environment.data[day].get("available_at")) is None
        note = json.dumps(dict(version=1, cell=key, level=level, n=n, hits=yes,
            feature_clock="replay_close_assumption" if assumed else "source_observed_at"), separators=(",", ":"))
        return ID, p, note


def append_replay(db, environment):
    """Walk original creation times, revealing only strictly earlier settlements."""
    questions = state_questions(db, "replay")
    targets = sorted(questions, key=lambda q: (_instant(q["created_at"]), q["qid"]))
    labels = sorted((q for q in questions if q["status"] == "resolved" and
                     q["outcome"] in (0, 1) and _instant(q["created_at"]) is not None and
                     _instant(q["resolved_at"]) is not None and
                     _instant(q["created_at"]) < _instant(q["resolved_at"])),
                    key=lambda q: _instant(q["resolved_at"]))
    history, i, predictions = StateHistory(environment), 0, []
    missing = cold = 0
    for q in targets:
        cutoff = _instant(q["created_at"])
        while i < len(labels) and _instant(labels[i]["resolved_at"]) < cutoff:
            history.observe(labels[i])
            i += 1
        if environment.cell(q["day"], cutoff, "replay") is None:
            missing += 1
            continue
        prediction = history.predict(q["template"], q["day"], q["created_at"])
        if prediction is None:
            cold += 1
            continue
        name, probability, note = prediction
        predictions.append(("replay", q["qid"], name, probability, q["created_at"], note, 0))
    with db:
        db.execute("INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)", (ID, "rule", "1", DESCRIPTION))
        before = db.total_changes
        db.executemany("INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?)", predictions)
        added = db.total_changes - before
    return dict(questions=len(targets), forecasts=len(predictions), added=added,
                unavailable_environment=missing, cold_start=cold)


def conclusion(current, whole):
    positive = [r for r in whole if r["n"] >= 200 and r["skill"] is not None and
                r["skill"] > 0 and r["skill_ci95"] is not None and r["skill_ci95"][0] > 0]
    text = f"全历史回放有{len(positive)}个状态模板的技能分和95%区间下限均为正。"
    if positive:
        best = max(positive, key=lambda r:r["skill"])
        lo, hi = best["skill_ci95"]
        text += (f"其中{best['template']}配对N={best['n']:,}，技能分{best['skill']:.4f}，"
                 f"95%区间[{lo:.4f}, {hi:.4f}]。")
    text += f"近40日达到现行稳定标准的状态模板为{sum(bool(r['stable']) for r in current)}个。"
    return text


def skill_table(db, calendar, as_of, path=ROOT / "replay-rule-state.md"):
    from tournament import _deadline
    from scoreboard import score

    current = [r for r in score(db, "replay", as_of, calendar)["rows"] if r["forecaster_id"] == ID]
    all_pairs = defaultdict(list)
    cutoff = _instant(as_of + "T23:59:59.999999+08:00")
    for r in rows(db, """SELECT q.day,q.created_at,q.template,q.outcome,q.resolved_at,q.resolve_date,
            f.prob,f.made_at,b.prob base,b.made_at base_at FROM questions q
            JOIN forecasts f ON f.mode=q.mode AND f.qid=q.qid AND f.forecaster_id=?
            JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid AND b.forecaster_id='baseline'
            WHERE q.mode='replay' AND q.family='state' AND q.status='resolved' AND q.day<=?""", (ID, as_of)):
        resolved = _instant(r["resolved_at"])
        created = _instant(r["created_at"])
        if (r["outcome"] not in (0, 1) or created is None or resolved is None or
                not created < resolved <= cutoff or r["resolve_date"] not in calendar or
                r["resolve_date"] > as_of or resolved.date().isoformat() < r["resolve_date"]):
            continue
        deadline = _deadline(r["day"], calendar)
        p, error = _forecast(r["prob"], r["made_at"], deadline, resolved, cutoff)
        b, base_error = _forecast(r["base"], r["base_at"], deadline, resolved, cutoff)
        if error or base_error:
            continue
        y = r["outcome"]
        all_pairs[r["template"]].append((r["resolve_date"], (p-y)**2, (b-y)**2, p, y))
    whole = [dict(template=t, **_metrics(p)) for t, p in sorted(all_pairs.items())]
    lines = [f"# rule-state 历史回放 · {as_of}", "", conclusion(current, whole), "", P1_POLICY, "",
             "固定列与分档（上界包含）：breadth ≤0.4 / ≤0.6 / >0.6；昨日涨停溢价 ≤0 / >0；"
             "最高连板 ≤3 / >3；成交额五日变化 ≤0 / >0。四列联合分档，缺值独立成档。"
             "同档无历史时退回同题型频率，整个题型无历史则不答；概率限于[0.02,0.98]。"
             "仅吸收严格在题目created_at之前已结算的标签。历史daily_ohlc行没有实收戳，"
             "回放明确假定当日15:00收盘可知，不回写实收时间；前向新题只用source_observed_at实收戳，"
             "必须早于created_at，不能用上述假定替代。前向训练可使用此前回放中已成熟的历史标签。无参数搜索。", ""]
    def section(title, records):
        lines.extend([f"## {title}", "", "|题型|配对N|结算日数|Brier|同题基准Brier|技能分|95%区间|ECE|",
                      "|---|---:|---:|---:|---:|---:|---|---:|"])
        fmt = lambda x: "—" if x is None else f"{x:.4f}"
        for r in records:
            ci = r["skill_ci95"]
            lines.append("|" + "|".join([r["template"], str(r["n"]), str(r["n_settlement_days"]),
                *[fmt(r[k]) for k in ("brier", "baseline_brier", "skill")],
                "—" if ci is None else f"[{ci[0]:.4f}, {ci[1]:.4f}]", fmt(r["ece"])]) + "|")
        lines.append("")
    section("最近40个结算交易日（计分板口径）", current)
    section("全历史逐题回放（补充参考，不替代40日关口）", whole)
    lines.append("区间沿用计分板：同一结算日整组配对重抽2000次，固定种子20261105，95%分位区间。"
                 "五日题的标签重叠仍按现行结算日口径计区间。回放记录中的made_at为模拟原出题时钟，"
                 "不是2026年11月5日已经发生过真实前向预测。")
    path.write_text("\n".join(lines) + "\n", encoding="utf8")
    result = dict(as_of=as_of, current=current, whole_history=whole, policy=P1_POLICY)
    path.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2), "utf8")
    return result


if __name__ == "__main__":
    from contextlib import closing
    from tournament import DB, connect, _calendar
    with closing(connect(DB)) as db:
        summary = append_replay(db, Environment.read())
        end = db.execute("SELECT MAX(day) FROM daily_runs WHERE mode='replay'").fetchone()[0]
        result = skill_table(db, _calendar(), end)
        print(json.dumps(dict(**summary, scoreboard=str(ROOT / "replay-rule-state.md"),
            current=[{k:r[k] for k in ("template", "n", "skill", "skill_ci95")} for r in result["current"]]), ensure_ascii=False))
