"""#12 P1 consumer: replay programs; live, family-pooled models and humans.

This changes scoring, not a predictor. Old forecasts remain historical evidence;
they do not validate a new predictor revision. Use a new forecaster_id for a
changed predictor, never relabel or overwrite an old forecast as the new one.
"""
from scoreboard import score, _number, _table

DEADLINE = "2026-11-30"
STATE_DEADLINE = "2026-12-31"


def _stable(row):
    ci = row["skill_ci95"]
    return bool(row["n"] >= 200 and row["skill"] is not None and row["skill"] > 0
                and ci is not None and ci[0] > 0)


def assess(db, as_of, calendar, reports=None):
    """Read-only. Historical windows end at the last replay day, not live as_of."""
    reports = dict(reports or {})
    replay_end = db.execute("""SELECT MAX(CASE WHEN status='resolved' AND resolve_date<=?
        AND substr(resolved_at,1,10)<=? THEN MAX(day,resolve_date) ELSE day END)
        FROM questions WHERE mode='replay' AND day<=?""",(as_of,as_of,as_of)).fetchone()[0]
    if "forward" not in reports:
        reports["forward"] = score(db,"forward",as_of,calendar)
    if replay_end and ("replay" not in reports or reports["replay"]["as_of"] != replay_end):
        reports["replay"] = score(db,"replay",replay_end,calendar)
    replay_rows = reports.get("replay",{}).get("rows",[])
    forward_rows = reports["forward"]["rows"]
    direction = {(r["family"],r["template"],r["forecaster_id"]):r for r in forward_rows}
    programs = []
    known={(r['family'],r['template'],r['forecaster_id']) for r in replay_rows}
    absent=[dict(family=r['family'],template=r['template'],forecaster_id=r['forecaster_id'],
                 n=0,skill=None,skill_ci95=None) for r in forward_rows
            if (r['family'],r['template'],r['forecaster_id']) not in known]
    for r in replay_rows+absent:
        if not r["forecaster_id"].startswith(("rule-","ml-")):
            continue
        live = direction.get((r["family"],r["template"],r["forecaster_id"]))
        n, skill = (live["n"],live["skill"]) if live else (0,None)
        if r["n"] < 200:
            status = "insufficient_replay_samples"
        elif not _stable(r):
            status = "replay_not_stable"
        elif skill is None:
            status = "forward_unconfirmed"
        elif skill < 0:
            status = "direction_reversed"
        else:
            status = "qualified"
        programs.append(dict(family=r["family"],template=r["template"],forecaster_id=r["forecaster_id"],
            n=r["n"],skill=r["skill"],skill_ci95=r["skill_ci95"],forward_n=n,forward_skill=skill,
            status=status,qualified=status=="qualified"))
    models = []
    for r in reports["forward"].get("family_rows",[]):
        insufficient = r["n"] < 200
        deferred = insufficient and r["family"] == "state" and DEADLINE <= as_of < STATE_DEADLINE
        qualified = _stable(r)
        status = ("qualified" if qualified else "deferred" if deferred else
                  "insufficient_samples" if insufficient else "not_stable")
        models.append(dict(r,status=status,qualified=qualified,
                           reassess_on=STATE_DEADLINE if insufficient and r["family"]=="state" else DEADLINE))
    qualified = sum(r["qualified"] for r in programs+models)
    deferred = sum(r["status"]=="deferred" for r in models)
    status = ("collecting" if as_of < DEADLINE else "passed" if qualified else
              "state_models_deferred" if deferred else "not_passed")
    return dict(as_of=as_of,deadline=DEADLINE,state_model_deadline=STATE_DEADLINE,
        status=status,passed=status=="passed",qualified_groups=qualified,deferred_state_groups=deferred,
        replay_as_of=replay_end,programs=programs,models_and_humans=models,
        window="40 settlement sessions; replay ends at replay_as_of; forward ends at as_of",
        minimum_paired_samples=200,
        revision_policy="旧预测只作原版本证据；改动预测者使用新ID，按下一周新题验收，不将旧题补写为新版本前向。")


STATUS = dict(collecting="尚在收集，未到11/30",passed="达到P1统计与方向要求",not_passed="尚未达到P1要求",
    state_models_deferred="状态模型样本不足，顺延至12/31",qualified="满足统计与方向要求",
    insufficient_replay_samples="回放样本不足",replay_not_stable="回放未稳定胜出",
    forward_unconfirmed="前向方向待确认",direction_reversed="前向技能方向翻转",
    deferred="样本不足，顺延12/31",insufficient_samples="样本不足",not_stable="尚未稳定胜出")


def render(assessment):
    a = assessment
    interval = lambda r:"—" if r["skill_ci95"] is None else "["+", ".join(map(_number,r["skill_ci95"]))+"]"
    lines=["## P1关口（#12）", "", f"截至{a['as_of']}：{STATUS[a['status']]}。"
           f"程序回放窗口截至{a['replay_as_of'] or '暂无回放'}；前向窗口截至{a['as_of']}。", "",
           "程序按family×template看回放，前向同组技能分≥0才记方向未翻转；没有成熟前向时写待确认。"
           "模型与人类仅用前向，同一family内全部模板的配对损失合并后计算Brier、技能分和区间，"
           "不平均各模板技能分、不跨预测者凑样本。近40个结算交易日N≥200、技能分>0且95%下限>0才稳定胜出。", ""]
    if a["programs"]:
        lines += [_table(["程序预测者","family","模板","回放N","回放技能","95%区间","前向N","前向技能","判断"],
            [[r["forecaster_id"],r["family"],r["template"],r["n"],_number(r["skill"]),interval(r),
              r["forward_n"],_number(r["forward_skill"]),STATUS[r["status"]]] for r in a["programs"]]), ""]
    if a["models_and_humans"]:
        lines += [_table(["模型/人类预测者","family合并","配对N","Brier","同题基准Brier","技能","95%区间","ECE","判断"],
            [[r["forecaster_id"],r["family"],r["n"],_number(r["brier"]),_number(r["baseline_brier"]),
              _number(r["skill"]),interval(r),_number(r["ece"]),STATUS[r["status"]]] for r in a["models_and_humans"]]), ""]
    else:
        lines += ["模型与人类尚无已发布的前向概率。", ""]
    lines += ["11/30状态模型不足200题写‘样本不足’，不算失败，12/31再判。其他组的判断独立进行。",
              a["revision_policy"]]
    return "\n".join(lines)+"\n"
