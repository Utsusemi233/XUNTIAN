"""P0 tournament CLI. The live command accepts neither a date nor a simulated clock."""
import argparse
import json
import sqlite3
import sys
from bisect import bisect_right
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from predictors import Frequencies, IDS, event_conditions
from rule_state import ID as STATE_ID, ENV_PATH, Environment, StateHistory, DESCRIPTION, P1_POLICY
from forward_ops import closing_window, require_window, backup_forward, running_daily

ROOT = Path(__file__).resolve().parent
DB = ROOT / "tournament.sqlite"
TZ = timezone(timedelta(hours=8))
REPLAY_START, REPLAY_END = "2020-08-01", "2026-10-31"
LIVE_START = "2026-11-06"
SCHEMA = """
CREATE TABLE IF NOT EXISTS questions (
 mode TEXT, qid TEXT, day TEXT, created_at TEXT, family TEXT, template TEXT, subject TEXT,
 text TEXT, rule TEXT, features TEXT, horizon_days INTEGER, resolve_date TEXT, base_rate REAL,
 status TEXT, outcome INTEGER, resolved_at TEXT, resolution_note TEXT, PRIMARY KEY(mode,qid)
);
CREATE INDEX IF NOT EXISTS due ON questions(mode,status,resolve_date);
CREATE INDEX IF NOT EXISTS question_day ON questions(mode,day);
CREATE TABLE IF NOT EXISTS forecasts (
 mode TEXT, qid TEXT, forecaster_id TEXT, prob REAL, made_at TEXT, note TEXT, tokens INTEGER,
 PRIMARY KEY(mode,qid,forecaster_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS forecasters (
 forecaster_id TEXT PRIMARY KEY, kind TEXT, version TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS daily_runs (
 mode TEXT, day TEXT, published_at TEXT, issued INTEGER, forecasts INTEGER, resolved INTEGER,
 void INTEGER, cold_start INTEGER, PRIMARY KEY(mode,day)
);
CREATE TABLE IF NOT EXISTS daily_recovery (
 day TEXT PRIMARY KEY, attempted_at TEXT, status TEXT, detail TEXT
);
"""


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def connect(path):
    db = sqlite3.connect(path, timeout=90)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    db.executemany("INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)", [
        (IDS[0], "baseline", "P0.1", "本题型所有已成熟历史的频率"),
        (IDS[1], "rule", "P0.1", "按板高、制度、市值档及状态分层；其他题用基础率"),
        (IDS[2], "rule", "P0.1", "按公告类别、市值档或首板条件分层；其他题用基础率"),
        (STATE_ID, "rule", "1", DESCRIPTION),
    ])
    db.commit()
    return db


def _clock():
    return datetime.now(TZ)

def _calendar():
    meta = ROOT.parent / "private/research/market-patterns-20261105/market-cache.json"
    provider = Path(json.loads(meta.read_text("utf8"))["provider"])
    return (provider / "calendars/day_future.txt").read_text("utf-8-sig").splitlines()


def _stamp(dt):
    return dt.astimezone(TZ).isoformat(timespec="microseconds")


def _deadline(day, calendar):
    i = bisect_right(calendar, day)
    if i == len(calendar):
        raise ValueError(f"交易日历缺少 {day} 之后的交易日")
    return datetime.fromisoformat(calendar[i] + "T09:15:00+08:00")


def _normalize(draft, day, calendar, future):
    family, template, subject = (str(draft[k]) for k in ("family", "template", "subject"))
    horizon = int(draft["horizon"])
    if horizon < 1 or future + horizon > len(calendar):
        raise ValueError(f"题目到期日超出日历 {day}, {template}, {horizon}")
    return (f"{day}:{family}:{template}:{subject}", family, template, subject, draft["text"],
            draft["rule"], draft.get("features") or {}, horizon, calendar[future + horizon - 1])


def _settle(db, market, mode, day, stamp, history):
    from event_questions import resolve_event
    from market import resolve_market

    due = db.execute("""SELECT qid,day,family,template,rule,features FROM questions WHERE mode=?
        AND status='open' AND resolve_date<=? ORDER BY resolve_date,qid""", (mode, day)).fetchall()
    updates = []
    resolved = void = 0
    for r in due:
        rule = json.loads(r["rule"])
        if rule.get("_long_question") or rule.get("_risk_return"):
            # These producers own their index refresh and settlement definitions.
            continue
        if rule.get("_rejected_question"):
            from p1_rejected import resolve_rejected
            resolver = resolve_rejected
        else:
            resolver = resolve_event if rule.pop("_event_question", False) else resolve_market
        outcome = resolver(market, day, rule)
        if outcome == "pending" and mode == "forward":
            continue
        if outcome in ("void", "pending"):
            note = "missing historical inputs" if outcome == "pending" else "void by rule"
            updates.append(("void", None, stamp, note, mode, r["qid"]))
            void += 1
        elif outcome in (0, 1):
            y = int(outcome)
            updates.append(("resolved", y, stamp, None, mode, r["qid"]))
            history.observe(r["family"], r["template"], json.loads(r["features"]), y)
            resolved += 1
        else:
            raise ValueError(f"结算器返回不识别的标签 {outcome!r}: {r['qid']}")
    db.executemany("""UPDATE questions SET status=?,outcome=?,resolved_at=?,resolution_note=?
        WHERE mode=? AND qid=?""", updates)
    return resolved, void


def make_drafts(market, day, cutoff, mode):
    from event_source import events_for
    from event_questions import event_questions
    from market import market_questions

    events = events_for(day, cutoff, mode)
    result = list(market_questions(market, day))
    if mode == "forward":
        from p1_phase import released
        if released(day):
            from p1_kronos import p1_questions
            result.extend(p1_questions(market, day))
    for draft in event_questions(market, day, events, cutoff=cutoff):
        draft = dict(draft)
        draft["rule"] = dict(draft["rule"], _event_question=True)
        event_conditions(day, draft["subject"], draft["features"], mode=mode)
        result.append(draft)
    return result


def publish(db, market, mode, day, history, make=make_drafts, clock=None):
    """One transaction per publication. Forecasts only consume previously resolved labels."""
    calendar = market.calendar
    future = bisect_right(calendar, day)
    if not future or calendar[future - 1] != day:
        raise ValueError(f"非交易日 {day}")
    replay = mode == "replay"
    clock = clock or _clock
    at = datetime.fromisoformat(day + "T20:10:00+08:00") if replay else clock()
    if not replay:
        if day < LIVE_START:
            raise ValueError("真实出题不早于 11 月 6 日")
        require_window(day, at)
    if at >= _deadline(day, calendar):
        raise ValueError("超过下一交易日 09:15，拒绝补预测")
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM daily_runs WHERE mode=? AND day=?", (mode, day)).fetchone()
        if old:
            return dict(old)
        settle_time = _stamp(at)
        settled, void = _settle(db, market, mode, day, settle_time, history)
        drafts = make(market, day, settle_time, mode)
        issued_at = at + timedelta(seconds=1) if replay else clock()
        if not replay:
            require_window(day, issued_at)
        if issued_at >= _deadline(day, calendar):
            raise ValueError("准备题目时已越过次日 09:15")
        stamp = _stamp(issued_at)
        state_predictions = {}
        if ENV_PATH.exists() and any(d["family"] == "state" for d in drafts):
            try:
                state_history = StateHistory.before(db, mode, stamp, Environment.read())
                state_predictions = {d["template"]: state_history.predict(d["template"], day, stamp)
                                     for d in drafts if d["family"] == "state"}
            except Exception as error:
                # This optional predictor must not stop P0's original publication.
                print(compact(dict(forecaster=STATE_ID,status="未就绪",reason=str(error))),file=sys.stderr)
        questions, forecasts = [], []
        cold = 0
        for draft in drafts:
            qid, family, template, subject, text, rule, features, horizon, end = _normalize(draft, day, calendar, future)
            rule = dict(rule)
            rule.setdefault("signal_day", day)
            base, predictions = history.predict(family, template, features)
            if family == "state":
                state_prediction = state_predictions.get(template)
                if state_prediction is not None:
                    predictions.append(state_prediction)
            cold += int(base is None)
            questions.append((mode,qid,day,stamp,family,template,subject,text,compact(rule),compact(features),
                              horizon,end,base,"open"))
            forecasts.extend((mode,qid,name,p,stamp,note,0) for name,p,note in predictions)
        db.executemany("""INSERT INTO questions(mode,qid,day,created_at,family,template,subject,text,rule,
            features,horizon_days,resolve_date,base_rate,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", questions)
        db.executemany("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?)", forecasts)
        db.execute("INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?)",
                   (mode,day,stamp,len(questions),len(forecasts),settled,void,cold))
    return dict(mode=mode,day=day,published_at=stamp,issued=len(questions),forecasts=len(forecasts),
                resolved=settled,void=void,cold_start=cold)


def calibration_figure(rows, path):
    groups = {}
    for row in rows:
        if row["n"]:
            groups.setdefault((row["family"],row["template"]),[]).append(row)
    if not groups:
        return ""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.lines import Line2D
    colors = {"baseline":"#374151","rule-promote":"#147973","rule-event":"#ad591c",STATE_ID:"#7554a3"}
    h = (len(groups)+2)//3
    fig, axes = plt.subplots(h,3,figsize=(12,h*3.25),squeeze=False,layout="constrained")
    for ax, ((family,template), series) in zip(axes.flat, sorted(groups.items())):
        ax.plot([0,1],[0,1],color="#bbbbbb",ls="--",lw=1)
        for row in series:
            bins = [b for b in row["calibration"] if b["n"]]
            ax.plot([b["mean_probability"] for b in bins], [b["outcome_rate"] for b in bins],
                    marker="o",ms=3,lw=1.1,alpha=.76,color=colors.get(row["forecaster_id"]))
        ax.set(xlim=(-.02,1.02),ylim=(-.02,1.02),title=f"{family} / {template}",
               xlabel="Forecast probability",ylabel="Observed frequency")
        ax.title.set_fontsize(9)
    for ax in list(axes.flat)[len(groups):]:
        ax.set_visible(False)
    fig.legend(handles=[Line2D([],[],color=c,label=name) for name,c in colors.items()],
               loc="outside upper center",ncol=len(colors),frameon=False)
    fig.savefig(path)
    plt.close(fig)
    return f"\n\n![近40个交易日各题型的十档概率与实际命中率]({path.name})\n"


def report(db, mode, day, calendar):
    from scoreboard import render, score
    from p1_gate import assess, render as render_p1

    metrics = score(db, mode, day, calendar)
    p1 = assess(db,day,calendar,reports={mode:metrics})
    runs = db.execute("""SELECT COUNT(*) days,COALESCE(SUM(issued),0) questions,
        COALESCE(SUM(forecasts),0) forecasts,COALESCE(SUM(resolved),0) resolved,
        COALESCE(SUM(void),0) void,COALESCE(SUM(cold_start),0) cold_start
        FROM daily_runs WHERE mode=? AND day<=?""", (mode, day)).fetchone()
    totals = dict(runs)
    # Sidecar replay producers add questions without re-running the original daily batch.
    totals["questions"], totals["cold_start"] = db.execute(
        "SELECT COUNT(*),COALESCE(SUM(base_rate IS NULL),0) FROM questions WHERE mode=? AND day<=?",
        (mode, day)).fetchone()
    # New program forecasters can visit existing replay questions independently.
    totals["forecasts"] = db.execute("""SELECT COUNT(*) FROM forecasts f
        JOIN questions q ON q.mode=f.mode AND q.qid=f.qid
        WHERE q.mode=? AND q.day<=?""", (mode, day)).fetchone()[0]
    settlements = dict(db.execute("""SELECT status,COUNT(*) FROM questions WHERE mode=?
        AND resolved_at<? GROUP BY status""",
        (mode, (datetime.fromisoformat(day).date()+timedelta(days=1)).isoformat())))
    totals.update(resolved=settlements.get("resolved",0), void=settlements.get("void",0))
    prefix = "历史回放" if mode == "replay" else "真实前向"
    header = (f"# {prefix}技能分表 · {day}\n\n累计 {totals['days']:,} 个出题日、"
              f"{totals['questions']:,} 道题、{totals['forecasts']:,} 个概率；"
              f"{totals['resolved']:,} 道已结算，{totals['void']:,} 道作废。"
              f"其中 {totals['cold_start']:,} 道出题时没有同题型已成熟历史，只用于积累标签。\n\n")
    winners = [r for r in metrics["rows"] if r["forecaster_id"]!="baseline" and r["stable"]]
    if winners:
        winner = max(winners,key=lambda r:r["skill"])
        lo,hi = winner["skill_ci95"]
        header += (f"按单模板统计，最近 40 个交易日有{len(winners)} 个预测者与题型组合达到稳定胜过基准的统计标准。"
                   f"其中技能分最高的是 {winner['forecaster_id']} 的 {winner['template']}，"
                   f"{winner['n']:,} 道配对题，技能分 {winner['skill']:.4f}"
                   f"（按结算日重抽的 95% 区间 {lo:.4f} 至 {hi:.4f}）。\n\n")
    else:
        header += "按单模板统计，最近 40 个交易日达到稳定胜过基准标准的预测者与题型组合为 0。\n\n"
    gate = ("\n\nP0 关口同时要求历史技能分表和真实任务自动出题、到期自动结算。"
            + P1_POLICY + "\n")
    if mode == "forward":
        live = db.execute("SELECT MIN(day) FROM daily_runs WHERE mode='forward' AND issued>0 AND day<=?", (day,)).fetchone()[0]
        gate += f"截至 {day}，首次真实出题日为 {live or '尚无'}，累计已结算真实题 {totals['resolved']:,} 道。\n"
    templates = db.execute("""SELECT family,template,COUNT(*) FROM questions
        WHERE mode=? AND day<=? GROUP BY family,template ORDER BY family,template""",(mode,day))
    listing = "\n\n## 已发布题型\n\n| 类别 | 模板 | 题数 |\n|---|---|---:|\n"
    listing += "".join(f"| {f} | {t} | {n:,} |\n" for f,t,n in templates)
    tagged = db.execute("""SELECT j.value,q.template,COUNT(*) FROM questions q,
        json_each(q.features,'$.paper_rules') j WHERE q.mode=? AND q.day<=?
        GROUP BY j.value,q.template""",(mode,day))
    listing += ("\n20% 非一字、市值至少 200 亿的首板，对应次日晋级题；"
                "回购对应次日开盘涨逾 2% 和五日同市值对照题。同股同日按一个对应模板计一次。"
                "原 3 日、20 日纸面盈亏和公告 21 日去重继续由原纸面账本计算。\n\n")
    listing += "".join(f"- {tag} → {t}，{n:,} 道。\n" for tag,t,n in tagged)
    path = ROOT / (f"weekly-forward-{day}.md" if mode == "forward" else "replay-skill.md")
    methodology = ("\n基础率使用本题型发布前已结算的全部结果。晋级规则按板高、制度、市值档与当天行情状态细分。"
                   "事件规则按公告类别、市值档、首板条件估计，也使用已有 #7-B 公告版本覆盖期内、"
                   "此前日期可见的扣非意外方向，以及 #7-D 的回购与控股股东增持公告共现条件。"
                   "各细分格以 20 个上一层频率的等效样本平滑；资料不足时退回较粗条件。\n")
    methodology += ("\nrule-state 仅回答状态题，使用环境表中预先固定的四列联合分档历史频率。"
                    "空档退回同题型频率；其独立全历史与40日成绩见 [rule-state 回放表](replay-rule-state.md)。\n")
    figure = calibration_figure(metrics["rows"], path.with_name(path.stem+"-calibration.svg"))
    pairs = ""
    if mode == "forward":
        from p1_pairs import render as render_pairs
        pairs = render_pairs(db,day,calendar)
    path.write_text(header + render(metrics) + render_p1(p1) + pairs + figure + methodology + listing + gate, encoding="utf8")
    gate_path = path.with_name(f"p1-gate-{day}.json")
    gate_path.write_text(json.dumps(p1,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf8")
    return dict(mode=mode,as_of=day,totals=totals,scoreboard=str(path),p1_gate=str(gate_path),p1_status=p1["status"])


def replay(db):
    from market import Market

    m = Market("replay")
    days = [d for d in m.calendar if REPLAY_START <= d <= REPLAY_END]
    done = {r[0] for r in db.execute("SELECT day FROM daily_runs WHERE mode='replay'")}
    todo = [d for d in days if d not in done]
    if todo:
        if any(d >= todo[0] for d in done):
            raise RuntimeError("回放已有晚于缺日的记录，不能以晚期标签回填")
        history = Frequencies.before(db, "replay", todo[0] + "T00:00:00.000000+08:00")
        for i, day in enumerate(todo,1):
            if not m.ready(day):
                raise RuntimeError(f"回放行情未就绪 {day}")
            line = publish(db, m, "replay", day, history)
            if i == 1 or i % 100 == 0:
                print(compact(line), flush=True)
    return report(db, "replay", days[-1], m.calendar)


def daily_line(db, day, run):
    """Whole-week pooled paired Brier for the daily line; weekly reports separate templates."""
    current = datetime.fromisoformat(day).date()
    monday = (current - timedelta(days=current.weekday())).isoformat()
    next_day = _stamp(closing_window(day)[1])
    rows = db.execute("""SELECT f.forecaster_id,COUNT(*),
        AVG((f.prob-q.outcome)*(f.prob-q.outcome)),AVG((b.prob-q.outcome)*(b.prob-q.outcome))
        FROM questions q JOIN forecasts f ON f.mode=q.mode AND f.qid=q.qid
        JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid AND b.forecaster_id='baseline'
        WHERE q.mode='forward' AND q.status='resolved' AND q.resolve_date BETWEEN ? AND ?
        AND q.resolved_at<? GROUP BY f.forecaster_id""",(monday,day,next_day))
    stats = {f:dict(n=0,brier=None,skill=None) for f in (*IDS, STATE_ID)}
    for f,n,b,base in rows:
        stats[f] = dict(n=n,brier=b,skill=1-b/base if base else None)
    counts = dict(db.execute("""SELECT status,COUNT(*) FROM questions WHERE mode='forward'
        AND resolved_at>=? AND resolved_at<? GROUP BY status""",(day+'T09:00:00.000000+08:00',next_day)))
    run = dict(run,resolved=counts.get("resolved",0),void=counts.get("void",0),week_scores=stats)
    items = []
    for name, stat in stats.items():
        skill = f"{stat['skill']:.4f}" if stat["skill"] is not None else "不可估"
        items.append(f"{name} Brier {stat['brier']:.4f} / 技能 {skill}" if stat["n"] else f"{name} 无成熟")
    run["daily_line"] = (f"{day} 出题 {run['issued']} 道，到期结算 {run['resolved']} 道，作废 {run['void']} 道。"
                         "当周合并题型：" + "，".join(items) + "。")
    if day == LIVE_START:
        actual = db.execute("SELECT COUNT(*) FROM questions WHERE mode='forward' AND day=?", (day,)).fetchone()[0]
        counts = dict(db.execute("""SELECT f.forecaster_id,COUNT(*) FROM forecasts f JOIN questions q
            ON q.mode=f.mode AND q.qid=f.qid WHERE q.mode='forward' AND q.day=? AND f.forecaster_id IN (?,?,?)
            GROUP BY f.forecaster_id""",(day,*IDS)))
        run["first_forward_batch"] = dict(questions=actual, forecasts={name:counts.get(name,0) for name in IDS})
    elif day == "2026-11-09":
        counts = dict(db.execute("""SELECT status,COUNT(*) FROM questions WHERE mode='forward'
            AND day=? AND resolve_date=? GROUP BY status""",(LIVE_START,day)))
        run["first_batch_due"] = {s:counts.get(s,0) for s in ("resolved","void","open")}
    return run


def daily(db, *, recover=False):
    now = _clock()
    day = now.date().isoformat()
    if recover:
        return recover_daily(db, now)
    if day < LIVE_START:
        return daily_line(db,day,dict(mode="forward",day=day,status="warmup",issued=0,first_eligible=LIVE_START))
    from market import Market
    m = Market("forward")
    if day not in m.calendar:
        if day > m.calendar[-1]:
            raise ValueError("交易日历未覆盖今日")
        return dict(mode="forward",day=day,status="非交易日",issued=0)
    return _daily(db, m, day)


def _daily(db, m, day):
    now = _clock()
    require_window(day, now)
    if not m.ready(day):
        raise ValueError("当日收盘行情未就绪")
    completed = db.execute("SELECT * FROM daily_runs WHERE mode='forward' AND day=?", (day,)).fetchone()
    if completed:
        line = daily_line(db,day,dict(completed))
        with db:
            db.execute("UPDATE daily_recovery SET status='complete',detail=NULL WHERE day=?", (day,))
        line['backup'] = backup_forward(db, day)
        return line
    last_replay = db.execute("SELECT MAX(day) FROM daily_runs WHERE mode='replay'").fetchone()[0]
    expected = max(d for d in m.calendar if REPLAY_START<=d<=REPLAY_END)
    if last_replay != expected:
        raise ValueError("历史频率尚未回放到 2026 年 10 月最后一个交易日")
    history = Frequencies.before(db, "forward", _stamp(now))
    # Mature questions can settle even if today's disclosure fetch fails.
    with db:
        db.execute("BEGIN IMMEDIATE")
        _settle(db, m, "forward", day, _stamp(now), history)
    from event_source import prepare_forward
    prepare_forward(day)
    line = publish(db,m,"forward",day,history)
    line = daily_line(db,day,line)
    with db:
        db.execute("UPDATE daily_runs SET resolved=?,void=? WHERE mode='forward' AND day=?",
                   (line['resolved'],line['void'],day))
        db.execute("UPDATE daily_recovery SET status='complete',detail=NULL WHERE day=?", (day,))
    line['backup'] = backup_forward(db, day)
    return line


def recover_daily(db, now):
    """One recovery attempt per signal day, including its following calendar morning."""
    sessions = _calendar()
    if now.date().isoformat() > sessions[-1]:
        raise ValueError('交易日历未覆盖今日')
    missed = []
    with db:
        for day in sessions:
            if day < LIVE_START:
                continue
            if now < closing_window(day)[1]:
                break
            if db.execute("SELECT 1 FROM daily_runs WHERE mode='forward' AND day=?", (day,)).fetchone():
                continue
            prior = db.execute('SELECT status FROM daily_recovery WHERE day=?', (day,)).fetchone()
            if prior and prior[0] == 'missed':
                continue
            db.execute("""INSERT INTO daily_recovery VALUES(?,?,'missed','09:00前未发布，不倒填')
                ON CONFLICT(day) DO UPDATE SET status='missed',detail=excluded.detail""", (day, _stamp(now)))
            missed.append(day)
    target = now.date() - timedelta(days=int(now.hour < 9))
    day = target.isoformat()
    result = dict(mode='forward', day=day, status='漏发' if missed else '未到补跑窗口', missed=missed)
    start, end = closing_window(day)
    if day < LIVE_START or day not in sessions or not start + timedelta(minutes=30) <= now < end:
        return result
    completed = db.execute("SELECT * FROM daily_runs WHERE mode='forward' AND day=?", (day,)).fetchone()
    if completed:
        # Publication succeeded but a previous backup might have failed.
        result = daily_line(db, day, dict(completed))
        with db:
            db.execute("UPDATE daily_recovery SET status='complete',detail=NULL WHERE day=?", (day,))
        result['backup'] = backup_forward(db, day)
        return result
    pid = running_daily()
    if pid is not None:
        return dict(result, status='原每日任务仍在运行', pid=pid)
    with db:
        claimed = db.execute("INSERT OR IGNORE INTO daily_recovery VALUES(?,?,'running',NULL)", (day, _stamp(now))).rowcount
    if not claimed:
        prior = dict(db.execute('SELECT * FROM daily_recovery WHERE day=?', (day,)).fetchone())
        return dict(result, status='已补跑一次', recovery=prior)
    try:
        from market import Market
        m = Market('forward')
        if not m.ready(day):
            import subprocess
            capture = ROOT.parent / 'private/research/market-patterns-20261105/forward/paper_daily.py'
            captured = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(capture), 'recover'], capture_output=True, text=True, encoding='utf8')
            if captured.returncode:
                raise RuntimeError('补跑收盘采集失败: ' + captured.stderr[-500:])
            m = Market('forward')
        result = _daily(db, m, day)
    except Exception as error:
        with db:
            db.execute("UPDATE daily_recovery SET status='failed',detail=? WHERE day=?", (str(error), day))
        raise
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("daily","weekly","replay"))
    parser.add_argument('--recover', action='store_true', help='20:40后至次日09:00前补跑一次；逾期只记漏发')
    args = parser.parse_args()
    try:
        with closing(connect(DB)) as db:
            if args.action == "replay":
                result = replay(db)
            elif args.action == "daily":
                result = daily(db, recover=args.recover)
            else:
                result = report(db,"forward",_clock().date().isoformat(),_calendar())
        print(compact(result))
        return 0
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as error:
        print(compact(dict(status="未就绪或执行失败",action=args.action,reason=str(error))),file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
