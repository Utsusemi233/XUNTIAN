"""Read-only paired Brier scoreboard for tournament.report().

score(db, mode, as_of, calendar) returns JSON-safe data. Main rows use the last
40 supplied trading sessions by questions.resolve_date; cumulative counts and
current-week metrics are separate. Forecast deadlines follow the next trading
day's 09:15 in UTC+8. No registrations are inferred from absent event activity.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
import math

import numpy as np

TZ = timezone(timedelta(hours=8))
WINDOW_SESSIONS = 40
BOOTSTRAP_REPS = 2000
BOOTSTRAP_SEED = 20261105


def _instant(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (result.replace(tzinfo=TZ) if result.tzinfo is None else result.astimezone(TZ))


def _day(value):
    try:
        result = date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return result.isoformat()


def _probability(value):
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None
    return p if math.isfinite(p) and 0 <= p <= 1 else None


def _forecast(probability, made_at, deadline, resolved_at, cutoff):
    p, at = _probability(probability), _instant(made_at)
    if p is None or at is None:
        return None, "invalid_probability_or_time"
    if at >= deadline:
        return None, "late_forecast"
    if at > cutoff or at >= resolved_at:
        return None, "forecast_not_before_resolution"
    return p, None


def _metrics(pairs):
    """A pair is (settlement date, predictor loss, baseline loss, probability, y)."""
    n = len(pairs)
    calibration = [dict(bin=i, lower=i / 10, upper=(i + 1) / 10,
                        n=0, mean_probability=None, outcome_rate=None,
                        absolute_gap=None) for i in range(10)]
    result = dict(n=n, n_settlement_days=0, brier=None, baseline_brier=None,
                  skill=None, skill_ci95=None, ci_unavailable_reason="no_pairs",
                  ece=None, calibrated=False, calibration=calibration)
    if not n:
        return result
    by_day = defaultdict(lambda: [0., 0.])
    bins = [[] for _ in range(10)]
    for day, loss, baseline_loss, p, y in pairs:
        by_day[day][0] += loss
        by_day[day][1] += baseline_loss
        bins[min(int(p * 10), 9)].append((p, y))
    total = np.array([by_day[d] for d in sorted(by_day)], dtype=float)
    loss, baseline_loss = total.sum(axis=0)
    ece = 0.
    for cell, values in zip(calibration, bins):
        if values:
            p, y = np.mean(values, axis=0)
            gap = float(abs(p - y))
            cell.update(n=len(values), mean_probability=float(p),
                        outcome_rate=float(y), absolute_gap=gap)
            ece += len(values) / n * gap
    result.update(n_settlement_days=len(by_day), brier=float(loss / n),
                  baseline_brier=float(baseline_loss / n), ece=float(ece),
                  calibrated=bool(ece < .05))
    if baseline_loss <= 0:
        result["ci_unavailable_reason"] = "zero_baseline_brier"
        return result
    result["skill"] = float(1 - loss / baseline_loss)
    if len(by_day) < 2:
        result["ci_unavailable_reason"] = "fewer_than_two_settlement_days"
        return result
    # Resample whole days, retaining both forecasters' matched questions and
    # the original number of questions in each sampled cluster.
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    sampled = rng.integers(0, len(total), size=(BOOTSTRAP_REPS, len(total)))
    sums = total[sampled].sum(axis=1)
    if np.any(sums[:, 1] <= 0):
        result["ci_unavailable_reason"] = "zero_baseline_in_resample"
        return result
    skills = 1 - sums[:, 0] / sums[:, 1]
    lo, hi = np.quantile(skills, [.025, .975])
    result.update(skill_ci95=[float(lo), float(hi)], ci_unavailable_reason=None)
    return result


def score(db, mode, as_of, calendar):
    """Score one mode without changing the connection or database.

    Counts/calibration use paired, resolved questions only. resolved_at must be
    visible by as_of; resolve_date is the settlement-day bootstrap cluster.
    Same-day rows are not independent bootstrap samples. All-history counts do
    not enter the rolling stability gate. Registration changes are unavailable
    in the two-table interface, so the weekly report states no recorded change.
    """
    if mode not in ("replay", "forward"):
        raise ValueError("mode must be replay or forward")
    as_of_day = _day(as_of)
    if as_of_day != as_of:
        raise ValueError("as_of must be YYYY-MM-DD")
    normalized = {_day(d) for d in calendar}
    if None in normalized:
        raise ValueError("calendar must contain ISO trading dates")
    sessions = sorted(normalized)
    past = sessions[:bisect_right(sessions, as_of)]
    window_days = past[-WINDOW_SESSIONS:]
    window_set, calendar_set = set(window_days), set(sessions)
    cutoff = datetime.combine(date.fromisoformat(as_of), time.max, TZ)
    week_start = (cutoff.date() - timedelta(days=cutoff.weekday())).isoformat()
    current, weekly = defaultdict(list), defaultdict(list)
    family_current, family_weekly = defaultdict(list), defaultdict(list)
    family_keys, family_cumulative = set(), Counter()
    cumulative, cumulative_days = Counter(), defaultdict(set)
    keys, excluded = set(), Counter()
    activity = defaultdict(lambda: dict(issued=0, resolved=0, days=set()))
    first_published = {}
    counts = dict(cumulative_resolved_questions=0, window_resolved_questions=0,
                  week_resolved_questions=0, week_issued_questions=0)
    query = """SELECT q.qid,q.day,q.created_at,q.family,q.template,q.resolve_date,
        q.status,q.outcome,q.resolved_at,f.forecaster_id,f.prob,f.made_at,
        b.prob AS baseline_prob,b.made_at AS baseline_made_at
        FROM questions q LEFT JOIN forecasts f ON f.mode=q.mode AND f.qid=q.qid
        LEFT JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid AND b.forecaster_id='baseline'
        WHERE q.mode=? AND q.day<=? ORDER BY q.qid,f.forecaster_id"""
    cursor = db.execute(query, (mode, as_of))
    columns = [c[0] for c in cursor.description]
    last_qid = object()
    context = None
    for values in cursor:
        r = dict(zip(columns, values))
        if r["qid"] != last_qid:
            last_qid = r["qid"]
            created, resolved = _instant(r["created_at"]), _instant(r["resolved_at"])
            issue_day, settle_day = _day(r["day"]), _day(r["resolve_date"])
            visible = created is not None and created <= cutoff and issue_day is not None
            family, template = str(r["family"]), str(r["template"])
            if visible:
                key = (family, template)
                first_published[key] = min(first_published.get(key, issue_day), issue_day)
            ready = bool(visible and r["status"] == "resolved" and r["outcome"] in (0, 1)
                         and settle_day in calendar_set and settle_day <= as_of
                         and resolved is not None and created < resolved <= cutoff
                         and resolved.date().isoformat() >= settle_day)
            i = bisect_right(sessions, issue_day) if issue_day else len(sessions)
            deadline = (_instant(sessions[i] + "T09:15:00+08:00") if i < len(sessions) else None)
            if ready and deadline is None:
                ready = False
                excluded["missing_next_session"] += 1
            if visible and week_start <= issue_day <= as_of:
                counts["week_issued_questions"] += 1
                activity[family, template]["issued"] += 1
                activity[family, template]["days"].add(issue_day)
            if ready:
                counts["cumulative_resolved_questions"] += 1
                counts["window_resolved_questions"] += int(settle_day in window_set)
                if week_start <= settle_day <= as_of:
                    counts["week_resolved_questions"] += 1
                    activity[family, template]["resolved"] += 1
                    activity[family, template]["days"].add(settle_day)
                base, base_error = _forecast(r["baseline_prob"], r["baseline_made_at"], deadline, resolved, cutoff)
            else:
                base, base_error = None, None
            context = (visible, ready, family, template, settle_day, resolved, deadline, base, base_error)
        visible, ready, family, template, settle_day, resolved, deadline, base, base_error = context
        forecaster = r["forecaster_id"]
        if not visible or forecaster is None:
            continue
        key = (family, template, str(forecaster))
        keys.add(key)
        pooled = mode == "forward" and str(forecaster).startswith(("llm-", "human-"))
        family_key = (family, str(forecaster))
        if pooled:
            family_keys.add(family_key)
        if not ready:
            continue
        p, error = _forecast(r["prob"], r["made_at"], deadline, resolved, cutoff)
        if error:
            excluded[error] += 1
            continue
        if base is None:
            excluded["missing_or_invalid_paired_baseline"] += 1
            continue
        y = int(r["outcome"])
        pair = (settle_day, (p - y) ** 2, (base - y) ** 2, p, y)
        cumulative[key] += 1
        cumulative_days[key].add(settle_day)
        if pooled:
            family_cumulative[family_key] += 1
        if settle_day in window_set:
            current[key].append(pair)
            if pooled:
                family_current[family_key].append(pair)
        if week_start <= settle_day <= as_of:
            weekly[key].append(pair)
            if pooled:
                family_weekly[family_key].append(pair)
    rows, cumulative_rows, week_rows = [], [], []
    for family, template, forecaster in sorted(keys):
        key = (family, template, forecaster)
        identity = dict(family=family, template=template, forecaster_id=forecaster)
        row = dict(identity, **_metrics(current[key]), n_cumulative=cumulative[key])
        ci = row["skill_ci95"]
        row["stable"] = bool(forecaster != "baseline" and row["n"] >= 200 and
                             row["skill"] is not None and row["skill"] > 0 and ci is not None and ci[0] > 0)
        rows.append(row)
        cumulative_rows.append(dict(identity, n=cumulative[key], n_settlement_days=len(cumulative_days[key])))
        if weekly[key]:
            week_rows.append(dict(identity, **_metrics(weekly[key])))
    stable_rows = [r for r in rows if r["stable"]]
    family_rows = [dict(family=f,forecaster_id=p,**_metrics(family_current[f,p]),
                        n_cumulative=family_cumulative[f,p]) for f,p in sorted(family_keys)]
    family_week_rows = [dict(family=f,forecaster_id=p,**_metrics(family_weekly[f,p]))
                        for f,p in sorted(family_keys) if family_weekly[f,p]]
    return dict(mode=mode, as_of=as_of,
                window=dict(start=window_days[0] if window_days else None,
                            end=window_days[-1] if window_days else None,
                            session_count=len(window_days), requested_sessions=WINDOW_SESSIONS,
                            n_resolved_questions=counts["window_resolved_questions"],
                            n_paired_forecasts=sum(r["n"] for r in rows)),
                rows=rows,
                family_rows=family_rows,
                cumulative=dict(n_resolved_questions=counts["cumulative_resolved_questions"],
                                n_paired_forecasts=sum(cumulative.values()), rows=cumulative_rows),
                week=dict(start=week_start, end=as_of, issued_questions=counts["week_issued_questions"],
                          resolved_questions=counts["week_resolved_questions"], rows=week_rows,
                          family_rows=family_week_rows,
                          first_published_templates=[dict(family=k[0], template=k[1], first_day=day)
                                                     for k, day in sorted(first_published.items())
                                                     if week_start <= day <= as_of],
                          template_activity=[dict(family=k[0], template=k[1], issued=v["issued"],
                                                  resolved=v["resolved"], active_days=len(v["days"]))
                                             for k, v in sorted(activity.items())],
                          template_changes=dict(status="unchanged", added=[], removed=[],
                                                reason="No registration-change input; event inactivity is not a deletion.")),
                gate=dict(passed=bool(stable_rows), stable_groups=len(stable_rows),
                          minimum_paired_samples=200, basis="rolling_40_settlement_sessions"),
                bootstrap=dict(unit="resolve_date", repetitions=BOOTSTRAP_REPS,
                               confidence=.95, seed=BOOTSTRAP_SEED),
                excluded_forecasts_as_of=dict(excluded))


def _number(value):
    return "—" if value is None else f"{value:.4f}"


def _label(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def _table(headers, values):
    return "\n".join(["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"] +
                     ["| " + " | ".join(_label(v) for v in row) + " |" for row in values])


def render(report):
    """Render current-window skill, this-week activity, and separate history totals."""
    window, total, week = report["window"], report["cumulative"], report["week"]
    rows = []
    for r in report["rows"]:
        ci = r["skill_ci95"]
        interval = "—" if ci is None else f"[{ci[0]:.4f}, {ci[1]:.4f}]"
        rows.append([r["family"], r["template"], r["forecaster_id"], r["n"], r["n_settlement_days"],
                     _number(r["brier"]), _number(r["baseline_brier"]), _number(r["skill"]), interval,
                     _number(r["ece"]), "是" if r["stable"] else "否", r["n_cumulative"]])
    lines = [f"## 最近 {window['session_count']} 个交易日", "",
             f"模式：{report['mode']}；截至 {report['as_of']}（UTC+8）。结算窗口："
             f"{window['start'] or '无'} 至 {window['end'] or '无'}。"
             f"窗口已结算题 {window['n_resolved_questions']:,} 道；可比预测 {window['n_paired_forecasts']:,} 条。", "",
             _table(["类别", "题型", "预测者", "40日配对N", "结算日数", "Brier", "同题基线Brier", "技能分", "技能95%区间", "ECE", "稳定胜过", "全累计配对N"], rows)
             if rows else "暂无可比的已结算预测。", "",
             "技能分为 1−预测者Brier/同题baseline Brier；区间按结算交易日整批配对重抽。"
             "仅最近40交易日配对样本≥200、技能分>0且95%下界>0才标稳定胜过。"
             "不足两个结算日或基线Brier为零时不报有效区间。ECE按10档加权绝对校准差计算，<0.05为校准。", "",
             "全历史累计：已结算题 " + f"{total['n_resolved_questions']:,} 道；可比预测 {total['n_paired_forecasts']:,} 条。"
             "累计数不参与40日稳定性门槛。", "", "## 本周统计", "",
             f"{week['start']} 至 {week['end']}：新题 {week['issued_questions']:,} 道，结算 {week['resolved_questions']:,} 道。", ""]
    week_rows = [[r["family"], r["template"], r["forecaster_id"], r["n"], _number(r["brier"]),
                  _number(r["baseline_brier"]), _number(r["skill"]), _number(r["ece"])] for r in week["rows"]]
    first = week["first_published_templates"]
    first_line = ("本周首次发布：" + "；".join(
        f"{_label(r['family'])}/{_label(r['template'])}（{r['first_day']}）" for r in first) + "。"
        if first else "本周首次发布：无。")
    lines += [_table(["类别", "题型", "预测者", "本周配对N", "Brier", "同题基线Brier", "技能分", "ECE"], week_rows)
              if week_rows else "本周尚无可比的已结算预测。", "",
              first_line, "",
              "题型注册变更：无变化（未提供注册变更记录；偶发无事件不视为删除）。", ""]
    if week["template_activity"]:
        lines += [_table(["类别", "题型", "本周出题", "本周结算", "活动日数"],
                         [[r["family"], r["template"], r["issued"], r["resolved"], r["active_days"]]
                          for r in week["template_activity"]]), ""]
    lines += ["单模板窗口统计（不代替P1关口）：" + (f"{report['gate']['stable_groups']} 个预测者×题型达到40日稳定胜过标准。"
                                if report["gate"]["passed"] else "尚无预测者×题型达到40日稳定胜过标准。")]
    return "\n".join(lines) + "\n"
