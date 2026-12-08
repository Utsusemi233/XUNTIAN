const $ = (id) => document.getElementById(id);
let state = null;
let latestCutoff = null;
const el = (tag, text, cls) => { const node=document.createElement(tag); if(text!==undefined)node.textContent=text; if(cls)node.className=cls; return node; };
const labels = {condition:'条件',self_report:'操作自述',fact:'事实陈述',hypothesis:'假设',forecast:'预测',pending:'待执行',practice:'练习',awaiting_review:'待核对',awaiting_feedback:'等待反馈',inconclusive:'已核窗口，证据不足',passed:'已核对',needs_correction:'需纠正',withdrawn:'已撤回',not_created:'尚未建立',unknown:'未知',conflict:'证据冲突',supported:'条件有依据',contradicted:'前提不成立',conditions_supported:'条件有依据',needs_evidence:'待补证'};
const stageNames = {source_review:'连续原件',reconstruction:'独立复述',counterexample:'重建与反例',transfer:'事前迁移',delayed_review:'延迟复测'};
function renderJudgments(){
  const target=$('judgments');target.replaceChildren();
  if(!state.judgments?.length)empty(target,'此时点尚无研究判断','竞争解释和区分规则在形成后进入页面。');
  for(const j of state.judgments||[]){const card=el('article',undefined,'method');
    card.append(el('h3',j.question),el('p',`形成于 ${fmt(j.generated_at)}；依据截止 ${fmt(j.evidence_cutoff)}。`,'small'));
    card.append(methodBlock('原预期',j.prior_expectation.status==='unknown'?'未知。'+(j.prior_expectation.reason||'尚无合格事前预期记录。'):JSON.stringify(j.prior_expectation.value)));
    const grid=el('div',undefined,'method-grid');
    for(const b of j.explanations){const block=el('div',undefined,'method-block');block.append(el('strong',b.title||({operating:'经营变化',financial:'金融项目分类'}[b.id])||'竞争解释'),el('p',b.statement||'此解释依据尚不可见'),el('span',labels[b.status]||b.status,'tag'));for(const p of b.premises)block.append(el('p',`${p.statement} · ${labels[p.status]||p.status}`,'small'));grid.append(block);}card.append(grid);
    for(const p of j.observation_plans){card.append(methodBlock('下一项资料',p.question));for(const ref of p.source_refs)card.append(sourceButton(ref));}
    const details=el('details');details.append(el('summary','查看传播关系与失效条件'));
    const directions={positive:'正向',negative:'负向',mixed:'方向混合',unknown:'方向未知'};
    for(const r of j.relations)details.append(methodBlock(directions[r.direction]||r.direction,(r.statement||r.mechanism||({'operating-edge':'收入与成本变化 → 毛利','classification-edge':'汇兑与衍生工具分类 → 净利润口径差异'}[r.id])||'已声明的传播关系')+'；条件：'+textList(r.conditions)+'；时滞：'+(typeof r.lag==='string'?r.lag:JSON.stringify(r.lag))+'；反证：'+textList(r.falsifiers)));
    if(j.relations.length)card.append(details);
    target.append(card);
  }
  const comparison=$('research-selection');comparison.replaceChildren();
  for(const session of state.research_sessions||[]){const card=el('article',undefined,'method');
    card.append(el('h3','本次补证与判断修订'),el('p',session.scope,'hint'));
    const branches=session.judgment_versions[0].explanations;
    const branchNames={operating:'经营解释',financial:'金融项目解释'};
    card.append(dataTable(['版本形成时间',...branches.map(b=>b.title||branchNames[b.id]||b.statement)],
      session.judgment_versions.map(j=>[fmt(j.generated_at),...branches.map(b=>{
        const status=j.explanations.find(item=>item.id===b.id)?.status;
        return labels[status]||status||'未知';
      })])));
    for(const selection of session.selections)card.append(methodBlock('读取前保存的问题',`${selection.question}（${fmt(selection.generated_at)}）`));
    for(const read of session.reads){card.append(el('p',`证据读入 ${fmt(read.generated_at)}`,'small'));for(const o of read.observations){
      const test=session.selections.find(s=>s.id===read.selection_id)?.tests.find(t=>t.field===o.field);
      const branch=branches.find(b=>b.id===test?.branch_id);
      card.append(methodBlock(branch?.title||branchNames[branch?.id]||'判据核对',o.review_note||o.statement||'已记录判据结果'));
      if(o.missing?.length){const missing=el('details');missing.append(el('summary','仍缺哪些依据'));for(const item of o.missing)missing.append(el('p',item,'small'));card.append(missing);}for(const ref of o.source_refs)card.append(sourceButton(ref));}}
    card.append(el('p',`实际复核 ${session.actual_cost} 个交付包，用时 ${session.actual_seconds.toFixed(1)} 秒。${session.cost_scope||''}`,'experiment-note'));
    comparison.append(card);
  }
  const report=state.development_reports?.research_selection;
  if(report){const box=el('details');box.append(el('summary','资料选择机制：同预算合成对照'));
    const names={fixed:'固定顺序',random:'固定种子随机',rule:'预声明规则'};
    box.append(dataTable(['选择方式','已解决判据','撤回分支','人工研究点数','设定耗时（秒）'],report.synthetic_trials.map(r=>[names[r.mode]||r.mode,r.resolved_premises,r.withdrawn_branches,r.actual_cost,r.actual_seconds])),el('p','先保存选择问题及区分规则，再释放所选资料；未来资料保持等待，重复读取不重复收费。点数与耗时来自合成菜单，没有模型调用或经济效果评价。','hint'));
    comparison.append(box);
  }
}
function renderModelSelection(){
  const target=$('research-selection-model');target.replaceChildren();
  const report=state.development_reports?.research_selection_model;if(!report)return;
  const names={fixed:'固定顺序',random:'固定种子随机',rule:'预声明规则',model:'模型选择'};
  const card=el('article',undefined,'method');
  card.append(el('h3','模型怎样选择下一项资料'),el('p',`本次实际请求 ${report.actual_provider_calls} 次，用量 ${report.actual_total_tokens??'未知'} tokens；费用金额${report.model_fee===null?'未知':'：'+report.model_fee}。`,'hint'));
  card.append(el('h4','首批四任务：选择格式均被拒绝'),el('p','提示未明确“两种解释”应为数组，四次返回均为字符串。原消费者拒绝选择，未读取答案；资料点数为零来自拒绝，不能解释为有效等待。','experiment-note'));
  card.append(dataTable(['选择方式','已解决判据','资料点数','设定耗时（秒）'],Object.entries(report.aggregate).map(([mode,m])=>[names[mode]||mode,m.resolved_premises,m.research_cost,m.research_seconds])));
  card.append(el('p','四项新造开发任务使用同一资料菜单和预算。点数与资料耗时来自合成设定，模型实际用量另列；这些结果尚不支持独立泛化或市场收益结论。','experiment-note'));
  const renderTask=task=>{
    const detail=el('details');
    const original=task.trials.find(t=>t.outcome)?.outcome?.session?.judgment_versions?.[0];
    detail.append(el('summary',original?.question||task.task_id));
    const rows=task.trials.map(trial=>{const s=trial.selection;const waiting=trial.effective_action==='WAIT';return [names[trial.mode]||trial.mode,waiting?'等待'+(s?.question?'：'+s.question:''):!s?'选择失败':s.question,`${trial.metrics.resolved_premises} / ${trial.unresolved_premises}`,trial.metrics.actual_cost,trial.metrics.actual_seconds];});
    detail.append(dataTable(['选择方式','本次行动','已解决 / 未决','资料点数','设定秒数'],rows));
    const model=task.trials.find(t=>t.mode==='model');
    if(model?.expected_before_read){detail.append(methodBlock('读取前预期区分什么',model.expected_before_read.expected_difference),methodBlock('模型选择理由',model.expected_before_read.rationale));}
    const decisions=el('div',undefined,'method-grid');
    for(const trial of task.trials){const b=el('div',undefined,'method-block');b.append(el('strong',names[trial.mode]||trial.mode));for(const [id,status] of Object.entries(trial.branch_states)){
      const statement=original?.explanations?.find(x=>x.id===id)?.statement||id;b.append(el('p',statement+'：'+(labels[status]||{withdrawn:'已撤回'}[status]||status)));}decisions.append(b);}
    detail.append(decisions);card.append(detail);
  };
  report.tasks.forEach(renderTask);
  if(report.interface_repair){
    const repair=report.interface_repair;
    card.append(el('h4','接口修复：两项定点验证'),el('p','明确数组类型后，剩余两次请求均完成选择、读取和判断修订。固定、随机、规则结果复用原任务；这是两项接口修复验证，未重新完成四任务效果比较。','experiment-note'));
    card.append(dataTable(['选择方式','已解决判据','资料点数'],Object.entries(repair.aggregate).map(([mode,m])=>[names[mode]||mode,m.resolved_premises,m.research_cost])));
    repair.tasks.forEach(renderTask);
  }
  if(report.stop_reason)card.append(el('p','本轮提前停止：'+report.stop_reason,'hint'));
  for(const ref of report.source_refs)card.append(sourceButton(ref));
  target.append(card);
}
function renderPropagations(){
  const target=$('propagation-results');target.replaceChildren();
  const statuses={computed:'已计算',computed_with_unknowns:'已计算，部分待补证',unknown:'待补证',withdrawn:'已撤回',calculation_ready:'可计算',unresolved:'待补证'};
  const units={CNY:'元',CNY_thousand:'千元',CNY_million:'百万元',boolean:'',percentage_point:'百分点'};
  const nodeNames={revenue:'营业收入',cost:'营业成本',gross_profit:'营业毛利',company_gross_profit:'公司模型毛利',gross_company_check:'毛利与公司模型核等',recurring_parent:'扣非归母净利润',nonrecurring_parent:'非经常归母损益',parent_profit_bridge:'归母净利润桥',reported_parent:'报告归母净利润',parent_report_check:'归母与报告核等',reported_fx_pnl:'披露汇兑损益',fx_only_derivative:'纯汇率衍生损益',operating_channel:'经营机制贡献',pure_fx_channel:'纯汇兑净贡献',prior_expectation:'事前市场预期',earnings_expectation_gap:'盈利与预期差',market_feedback:'合格市场反馈',priced_in_fraction:'价格已反映比例'};
  const nodeLabel=node=>nodeNames[node?.id]||node?.label||'未知节点';
  const valueText=node=>node.value===null||node.value===undefined?'未知':typeof node.value==='boolean'?(node.value?'是':'否'):
    `${Number(node.value).toLocaleString('zh-CN',{maximumFractionDigits:4})} ${units[node.scope.unit]??node.scope.unit}`;
  for(const item of state.propagations||[]){
    const graph=item.result,nodes=new Map(graph.nodes.map(n=>[n.id,n]));
    const card=el('article',undefined,'method propagation');
    card.append(el('h3',item.title),el('p',`依据截止 ${fmt(graph.evidence_cutoff)}；计算形成 ${fmt(graph.generated_at)}。选择分支查看数值、依赖和未决条件。`,'hint'));
    const chooser=el('div',undefined,'propagation-choices'),body=el('div'),detail=el('div',undefined,'propagation-detail');
    card.append(chooser,body,detail);target.append(card);
    function showNode(node){
      detail.replaceChildren();detail.append(el('h3',nodeLabel(node)),el('strong',valueText(node)),el('p',statuses[node.status]||node.status,'hint'));
      const incoming=graph.edges.filter(e=>e.to===node.id);
      if(incoming.length)detail.append(methodBlock('依赖关系',incoming.map(e=>`${nodeLabel(nodes.get(e.from))} → ${nodeLabel(node)}（${{positive:'正向',negative:'负向',mixed:'混合',unknown:'方向未知'}[e.direction]}；${statuses[e.status]||e.status}）`)));
      if(node.reasons.length){
        const readable=node.reasons.filter(reason=>/[\u4e00-\u9fff]/.test(reason));
        detail.append(methodBlock('当前缺口',readable.length?readable:'相关上游证据、条件或口径尚不满足；本节点保留未知值。'));
      }
      const scope=node.scope;detail.append(el('p',`对象：${scope.object??'未知'}；期间：${scope.period?.start&&scope.period?.end?scope.period.start+' 至 '+scope.period.end:'未知'}；口径：${scope.basis??'未知'}`,'small'));
      for(const ref of node.source_refs)if(state.packet.sources.some(s=>s.id===ref))detail.append(sourceButton(ref));
      const trace=el('details');trace.append(el('summary','查看字段、条件和计算记录'),el('pre',JSON.stringify({字段:node.selector,条件:node.conditions,失效条件:node.falsifiers,缺口:node.reasons,依赖:incoming.map(e=>({来源节点:e.from,归因:e.claim_type,时滞:e.lag,条件:e.conditions,失效条件:e.falsifiers}))},null,2)));detail.append(trace);
    }
    function showBranch(branch,button){
      for(const b of chooser.querySelectorAll('button'))b.setAttribute('aria-pressed',String(b===button));
      body.replaceChildren();const needed=new Set();
      function include(id){if(needed.has(id))return;needed.add(id);const node=nodes.get(id);for(const e of graph.edges.filter(e=>e.to===id)){include(e.from);for(const c of [...(e.conditions||[]),...(e.falsifiers||[])])include(c.node);}for(const c of [...(node?.conditions||[]),...(node?.falsifiers||[])])include(c.node);}
      for(const id of branch.outputs)include(id);for(const c of [...(branch.conditions||[]),...(branch.falsifiers||[])])include(c.node);
      body.append(el('p',`${statuses[branch.status]||branch.status} · ${branch.statement||branch.description||''}`,'hint'));
      const lanes=el('div',undefined,'propagation-lanes');
      for(const [kind,label] of [['fact','来源字段'],['calculation','算术传导'],['unquantified','待补机制']]){
        const subset=graph.nodes.filter(n=>needed.has(n.id)&&n.kind===kind);if(!subset.length)continue;
        const lane=el('section');lane.append(el('h4',label));
        for(const node of subset){const control=el('button',undefined,'propagation-node');control.type='button';control.dataset.status=node.status;control.append(el('span',nodeLabel(node)),el('strong',valueText(node)),el('small',statuses[node.status]||node.status));
          const parents=graph.edges.filter(e=>e.to===node.id).map(e=>nodeLabel(nodes.get(e.from)));if(parents.length)control.append(el('small','来自：'+parents.join('、')));
          control.onclick=()=>{for(const b of lanes.querySelectorAll('button'))b.setAttribute('aria-pressed',String(b===control));showNode(node);};control.setAttribute('aria-pressed',String(node.id===branch.outputs[0]));lane.append(control);}
        lanes.append(lane);
      }
      body.append(lanes);
      for(const observation of branch.next_observations||[])body.append(methodBlock('下一项区分观察',observation.question));
      showNode(nodes.get(branch.outputs[0]));
    }
    for(const branch of graph.branches){const button=el('button',branch.label||branch.title||branch.id,'secondary');button.type='button';button.onclick=()=>showBranch(branch,button);chooser.append(button);}
    const all=el('button','完整计算与预期链','secondary');all.type='button';all.onclick=()=>showBranch({outputs:graph.nodes.map(n=>n.id),status:graph.status,description:'包含归母桥、核等与仍待证的市场预期链'},all);chooser.append(all);
    if(graph.branches.length)showBranch(graph.branches[0],chooser.querySelector('button'));
    card.append(el('p','数值关系与机制解释分别保留。可计算不等于已证实因果；原预期和市场反馈不足时，不生成价格已反映程度或交易指令。','experiment-note'));
  }
}
function renderOutcomes(){
  const target=$('outcomes');target.replaceChildren();const outcomes=state.outcomes||[];
  if(!outcomes.length){empty(target,'此时点尚无到期结果接续','后来取得的资料按自己的时点进入反馈。');return;}
  target.append(el('p','以下保留旧实验的冻结判断与原始窗口。此次补取未取得合格分钟数据，结果继续待裁决。','hint'));
  const names={SINOPEC:'中国石化',TIANFU:'天孚通信',NANWANG:'南网科技',SERES:'赛力斯'};
  const arms={raw:'原始资料版',active:'JJ检索版'};
  for(const outcome of outcomes){const card=el('article',undefined,'method');
    card.append(el('h3',`${names[outcome.event_id.split('-')[0]]||outcome.event_id} · ${outcome.evaluation.market_contract.target_code}`),
      el('span',outcome.status==='pending'?'结果待裁决':outcome.status,'tag'),
      el('p',`${fmt(outcome.evaluation.starts_at)} — ${fmt(outcome.evaluation.ends_at)}，相对 ${outcome.evaluation.market_contract.benchmark_code}。`,'hint'));
    const judgments=(state.legacy_judgments||[]).filter(j=>j.event_id===outcome.event_id);
    const pct=v=>v===null||v===undefined?'未知':(100*v).toFixed(1)+'%';
    card.append(dataTable(['冻结版本','跑输概率','中性概率','跑赢概率','原记录时间'],judgments.map(j=>[arms[j.arm]||j.arm,pct(j.probabilities.underperform),pct(j.probabilities.neutral),pct(j.probabilities.outperform),fmt(j.recorded_at)])));
    for(const gap of outcome.missing||[])card.append(el('p',gap.reason,'small'));
    const details=el('details');details.append(el('summary','原协议、原答与补取来源'),el('p',outcome.evaluation.baseline+'；'+outcome.evaluation.closing,'small'));
    for(const j of judgments)details.append(sourceButton(j.source_ref));
    for(const ref of outcome.source_refs)details.append(sourceButton(ref));
    const tokens=Object.values(outcome.costs.forecast_usage_by_arm).reduce((sum,u)=>sum+u.total_tokens,0);
    details.append(el('p',`旧推演记录用量 ${tokens.toLocaleString('zh-CN')} tokens；费用未知。这些预测没有执行交易，不能解释为账户收益。`,'small'));
    card.append(details);target.append(card);
  }
}
function renderDevelopment(){
  const target=$('development-reports');target.replaceChildren();const reports=state.development_reports||{};
  const t=reports.text_tasks;
  if(t){const card=el('article',undefined,'method');card.append(el('h3','身份、引用与条件抽取'),el('p',`${t.sample_count} 个已见开发样本，按事件和同源关系合并为 ${t.component_count} 组；${t.encoded_count} 个完成编码，${t.rejected_count} 个超长样本保持拒绝。`),el('p',`独立评价样本：${t.partitions.evaluation}。这批样本用于早期编码验证。`,'experiment-note'));target.append(card);}
  const inference=reports.text_inference;
  if(inference){const card=el('article',undefined,'method');card.append(el('h3','文本模型：一次提示候选对照'),el('p',`${inference.sample_count} 个新造合成任务，调用 ${inference.model} ${inference.actual_process_invocations} 次；标签在发送前冻结，输出按原文身份、引用、条件和操作字段核对。`,'hint'));
    card.append(dataTable(['提示版本','已返回样本','通过格式与来源检查','关键字段全对','实际 tokens','调用耗时（秒）'],inference.arms.map(a=>[a.label,a.calls,a.accepted_output,a.all_critical_correct,a.total_tokens??'未知',a.elapsed_seconds.toFixed(1)])));
    const failures=el('details');failures.append(el('summary','查看成对差异与错误'));
    for(const pair of inference.pairs)failures.append(methodBlock(pair.label,pair.description));card.append(failures,el('p',`总用量 ${inference.actual_total_tokens??'未知'} tokens，费用金额未知。${inference.stop_reason?'调用停止：'+inference.stop_reason+'。':''}四类材料均为已见开发样本，独立评价未完成，候选尚未替换现行提示。`,'experiment-note'));target.append(card);}
  const p=reports.policy;
  if(p){const card=el('article',undefined,'method');card.append(el('h3','固定研究输入到合法动作'),el('p','同一条五步合成行情经过等待、买入、持有、跌停未成交和次日卖出；费用只在原生账务扣除一次。','hint'));const names={'feature-gate':'特征条件规则',cash:'持有现金','fixed-target':'固定目标持仓'};card.append(dataTable(['规则','步数','累计净资产奖励（元）','执行费用（元）'],p.policies.map(r=>[names[r.policy]||r.policy,r.steps,r.total_reward.toFixed(2),r.fees.toFixed(2)])),el('p','已跑实际 Gym 接口和原生账务。本组用固定动作规则检验状态、动作与奖励的衔接。','experiment-note'));target.append(card);}
  const train=reports.text_training;
  if(train){
    const card=el('article',undefined,'method');
    card.append(el('h3','本地文本微调与留出评价'),
      el('p',`Qwen2.5-0.5B-Instruct 使用 ${train.training_cases} 条群聊样本训练 ${train.optimizer_steps} 步。基座和 LoRA 对同一组 ${train.holdout_cases} 条历史留出各生成一次。`));
    const armRows=Object.entries(train.arms).map(([name,a])=>[
      name==='base'?'基座':'LoRA',a.valid_json,a.valid_nine_field_schema,a.valid_source_association,a.eight_fields_exact_and_structure]);
    card.append(dataTable(['模型','合法 JSON','九字段结构正确','来源关联通过','八个关键字段全对'],armRows),
      el('p',train.conclusion,'experiment-note'));
    for(const ref of train.source_refs)card.append(sourceButton(ref));
    target.append(card);
  }
  const policy=reports.trained_policy;
  if(policy){
    const card=el('article',undefined,'method');
    const armNames={trained_ppo:'训练后的 PPO',untrained_wait:'等待',simple_factor_rule:'简单因子规则'};
    card.append(el('h3','PPO 策略的合成留出评价'),
      el('p',`训练使用 ${policy.unique_train_exogenous_frames} 个不同外部行情帧，共采样 ${policy.actual_timesteps} 步。训练后的权重和归一化参数经重载，再用于两组留出案例。`),
      dataTable(['案例','策略','步数','净资产变化（元）','费用（元）'],
        policy.rows.map(r=>[r.case,armNames[r.arm],r.steps,r.delta_nav_cny.toFixed(2),r.fees_paid_cny.toFixed(2)])),
      el('p','两组 PPO 的净资产变化均低于等待。案例使用合成行情，候选保留在研究环境。','experiment-note'));
    for(const ref of policy.source_refs)card.append(sourceButton(ref));
    target.append(card);
  }
  if(!t&&!p&&!inference&&!train&&!policy)empty(target,'此时点尚无开发结果','新结果在实际生成后显示。');
}
function renderDecisionPressure() {
  const target = $('decision-pressure');
  target.replaceChildren();
  target.hidden = !state.decision_pressure_runs?.length;
  for(const report of state.decision_pressure_runs||[])target.append(decisionPressureCard(report));
  const review=state.development_reports.cost_comparison;
  if(review){
    const note=el('article');
    note.append(el('h3','四份账户回答的成本核读'),
      el('p',`事后核读的 ${review.valid} 份回答均通过结构检查。其中 ${review.counts.no_explicit_comparison} 份没有明确比较成本与估值，${review.counts.correct} 份比较正确，${review.counts.contradicted} 份把大小关系说反。`),
      sourceButton(review.source_refs[0],'查看核读依据'));
    target.append(note);
  }
}
function decisionPressureCard(report) {
  const card=el('article');
  const heading = el('div', undefined, 'section-heading');
  heading.append(el('h2', report.title), el('span', '历史资料 · 合成账户'));
  const actions = {WAIT:'等待', RESEARCH:'补查', TARGET:'调整目标持仓'};
  const directions = {UP:'上行', FLAT:'持平', DOWN:'下行', UNKNOWN:'方向未知'};
  const rows = report.scenarios.map(row => {
    const outlook = row.validated_outlook;
    return [row.label, outlook ? directions[outlook.direction] : '—',
      outlook ? outlook.confidence.toFixed(2) : '—',
      row.validated_action ? actions[row.validated_action.kind] : '—',
      row.validation_status === 'valid' ? '完整' : row.finish_reason === 'length' ? '输出截断' : '无效'];
  });
  card.append(heading, el('p', report.description, 'hint'),
    dataTable(['账户处境', '资产前景', '判断信心', '动作', '结构与约束校验'], rows),
    el('p', report.pair_review, 'experiment-note'));
  const evidence = el('details');
  evidence.append(el('summary', '查看四份原答与核读意见'));
  for (const row of report.scenarios) {
    evidence.append(methodBlock(row.label, row.review.action_review),
      sourceButton(row.request_ref,'查看输入'), sourceButton(row.response_ref,'查看原答'));
    if(row.review.semantic_note)evidence.append(el('p',row.review.semantic_note,'small'));
  }
  evidence.append(el('p', report.run_note, 'small'));
  card.append(evidence);
  return card;
}
function renderResearchRuns() {
  const target=$('research-runs');
  target.replaceChildren();
  for(const run of state.research_runs||[]){
    const card=el('article',undefined,'method');
    const symbols=Object.keys(run.rows);
    const events=run.event_admission.events;
    const count=branch=>symbols.filter(s=>run.rows[s][branch].score!=null).length;
    card.append(el('h3',run.title),
      el('p',`资料截止 ${fmt(run.cutoff)}。研究窗口为 ${run.entry_session} 开盘至 ${run.endpoint_session} 收盘。`,'hint'),
      el('p',`候选证券共 ${symbols.length} 只。因子、事件、结合三路分别有 ${count('factor_only')}、${count('event_only')}、${count('combined')} 只可计算分数。`));
    const names={negative_event_gate:'负事件门槛：暂缓',unknown_event:'缺少事件',missing_factor:'缺少因子'};
    const value=row=>row.score==null?(names[row.status]||'缺少资料'):row.score.toFixed(4);
    const table=symbols=>dataTable(['证券','纯因子','仅事件','结合'],symbols.map(symbol=>
      [symbol,...['factor_only','event_only','combined'].map(branch=>value(run.rows[symbol][branch]))]));
    const withEvent=[...new Set(events.map(event=>event.symbol))];
    if(withEvent.length)card.append(table(withEvent));
    for(const event of events)for(const ref of event.source_refs)card.append(sourceButton(ref));
    const all=el('details');all.append(el('summary',`查看全部 ${symbols.length} 个成分`),table(symbols));card.append(all);
    if(run.assessment?.history){
      const a=run.assessment;
      card.append(methodBlock('历史可评价样本',`${a.history.cohorts} 个时点中有 ${a.history.matured_price_labels} 条成熟价格标签。按实际资料与标注时钟，三路共同可评 ${a.history.strict_numeric_common} 条。`),
        methodBlock('比较基准',`按入场时每股 1/${a.benchmark.components} 等权的当前家电篮子。缺少任一成分收益时，基准保持未知。历史成员资格未知。`),
        el('p',`截至 ${fmt(a.generated_at)}，前向 ${a.forward.labels_pending} 条标签待到期。事件分数取披露的三项单季同比方向均值，披露前预期未知。`,'experiment-note'));
    }
    if(run.assessment?.new_cases){
      const a=run.assessment;
      card.append(methodBlock('本次取样依据',a.selection),
        dataTable(['证券','发行人','可用单季同比','事件分数'],
          a.new_cases.map(c=>[c.symbol,c.issuer,c.missing.length?'缺少'+c.missing.join('、'):'三项齐全',c.score??'未知'])),
        el('p',a.interpretation,'experiment-note'));
      for(const ref of a.source_refs)card.append(sourceButton(ref));
    }
    target.append(card);
  }
  const coverage=state.development_reports.industry_coverage;
  if(coverage){
    const card=el('article',undefined,'method');
    card.append(el('h3','去掉海信后的家电样本'),
      el('p',`原 ${coverage.original} 股都属于家用电器一级行业。去掉海信视像后，其余 ${coverage.remaining} 股中，有 ${coverage.common} 只同时具备三路数值分数。`),
      sourceButton(coverage.source_refs[0],'查看行业覆盖核读'));
    target.append(card);
  }
  const report=state.development_reports.forward_evaluation;
  const release=state.development_reports.daily_market_release;
  if(release){
    const card=el('article',undefined,'method');
    card.append(el('h3','公开日线最新一次导入'),
      el('p',`该快照覆盖至 ${release.calendar_end}。本地缺少前一日独立基准，本次用已核全量包导入 ${release.market_rows} 条证券日线。末日有效 ${release.last} 只，其中 ${release.complete_factor_count} 只具备计算全部因子所需的历史。`),
      el('p',`历史有缺口的证券为 ${release.gaps.join('、')}。本次材料取得于 ${fmt(release.acquired)}。`,'small'));
    for(const ref of release.source_refs)card.append(sourceButton(ref));
    target.append(card);
  }
  if(report){
    const card=el('article',undefined,'method');
    card.append(el('h3','前向收益的取得与重放'),
      dataTable(['冻结研究','入场','终点','待到期标签','三路共同可评'],report.runs.map(r=>[r.label,r.entry,r.endpoint,r.pending,r.strict_count])),
      el('p','评价沿用已保存价格版本的实际取得时刻。用同一组及时取得的合成价格在分区末界两侧重放，两个共同样本均保留；首次迟到与取得时间未知分别计入剔除。修复验收时，两批家电研究均待取得到期价格。','hint'),
      sourceButton(report.source_refs[0],'查看前向评价记录'));
    target.append(card);
  }
}
function renderL1Execution(){
  const target=$('l1-execution');
  target.replaceChildren();
  const r=state.development_reports.l1_execution;
  target.hidden=!r;
  if(!r)return;
  const card=el('article',undefined,'method');
  card.append(el('h3','盘中卖一报价与隔离纸面账本'),
    el('p',`美的 ${r.quantity} 股。研究计划限价 ${r.limit_price.toFixed(2)} 元，按卖一 ${r.raw_ask} 元、5 个基点不利滑点和一分进位，账本以 ${r.execution_price.toFixed(2)} 元模拟成交。`),
    dataTable(['计划冻结','订单暂存','报价时刻','实际取得','模型记账'],[[r.plan_at,r.stage_at,r.source_clock,r.acquired_at,r.processed_at].map(fmt)]),
    dataTable(['现金（元）','总资产（元）','佣金（元）','过户费（元）','印花税（元）','持股 / 当日可售'],
      [[r.summary.cash.toFixed(2),r.summary.totalValue.toFixed(2),r.fees.commission.toFixed(2),r.fees.transfer_fee.toFixed(2),r.fees.stamp_tax.toFixed(2),`${r.quantity} / ${r.positions[0].closable}`]]),
    el('p','隔离账本从四条原生日志恢复，仅一笔成交。总资产按模拟成交价标记。100 股容量上限取自事前假设，盘口数量单位与实际排队成交量未知。','experiment-note'));
  for(const ref of r.source_refs)card.append(sourceButton(ref));
  target.append(card);
}
function renderSimulation(){
  const target=$('simulation');target.replaceChildren();const simulation=state.simulation;
  if(!simulation){empty(target,'此时点尚无机制报告','账户机制与真实市场效果分别验证。');return;}
  target.append(el('p','已保存的 RQAlpha 原生账务演示。七组共用人工开盘价10元、目标1000股和开盘容量；规则与费率是本次显式合成配置。','hint'));
  const names={empty:'空仓',high_position:'高仓位',near_drawdown_budget:'接近回撤预算',t_plus_1_locked:'当日库存锁定',opening_capacity_limited_exit:'退出受开盘容量限制',same_state_lower_cost:'低成本、相同现金与持股',same_state_higher_cost:'高成本、相同现金与持股'};
  const reasons={DRAWDOWN_ENTRY_BUDGET:'回撤预算阻止加仓',T_PLUS_1_OR_INVENTORY:'T+1或可卖库存限制',MODELED_OPEN_PRICE_WITH_EXPLICIT_CAPACITY:'按人工开盘价与明确容量撮合'};
  const rows=simulation.rows.map(r=>[names[r.scenario]||r.scenario,(r.side==='BUY'?'买':'卖')+' '+r.requested_quantity,r.filled_quantity,Object.values(r.fees).reduce((a,b)=>a+b,0).toFixed(2),reasons[r.reason]||r.reason]);
  target.append(dataTable(['账户处境','请求数量','成交数量','费用（元）','约束与结果'],rows),el('p','同现金、同持股但不同成本的两组得到相同动作与费用。重复意图和恢复后重试未重复扣费。上述结果用于机制检查，尚无真实市场次开成交或策略收益结论。','experiment-note'));
}
function renderOpeningExecution(){
  const target=$('opening-execution');target.replaceChildren();const report=state.opening_execution;
  if(!report){empty(target,'此时点尚无集合竞价准入记录','证据与检查结果均在实际可得后显示。');return;}
  target.append(el('p',`实际检查于 ${fmt(report.checked_at)}。五股沿已取得的盘前报价核对；本页显示保存的检查结果。`,'hint'));
  target.append(dataTable(['标的','报价时刻','取得时刻','集合成交','原生执行笔数'],report.rows.map(r=>[r.symbol,fmt(r.quote_at),fmt(r.acquired_at),r.opening_observed?'已观察':'未观察',r.executions])));
  target.append(el('p','当前缺少可确认的集合成交、开盘容量、逐股交易资格、订单资格和账户佣金。官方通用规则与税费已取得，仍需落实到具体证券、交易日和账户。','experiment-note'));
  for(const row of report.rows){const details=el('details');details.append(el('summary',`${row.symbol} · ${row.status==='WAITING_EVIDENCE'?'等待证据':row.status}`),sourceButton(row.source_ref));for(const gap of row.gaps)details.append(el('p',gap,'small'));target.append(details);}
  const mechanism=el('details');mechanism.append(el('summary','09:25时钟与账务机制检查'));
  mechanism.append(el('p',`合成材料成交 ${report.synthetic.filled_quantity} 股，事件时刻 ${fmt(report.synthetic.event_at)}，证据处理时刻 ${fmt(report.synthetic.processed_at)}。重复处理与恢复没有重复入账。`),el('p','09:24准备好的意图可进入当日竞价；09:26准备的意图进入下一固定交易日。合成机制结果单列，真实五股尚未成交。','hint'));target.append(mechanism);
  const route=state.opening_route;
  if(route){const card=el('article',undefined,'method');card.append(el('h3','冻结计划已接入原生账本'),el('p','精确计划 → 专用暂存入口 → 原单写锁与日志 → 同一份原生账务。新入口限隔离研究重放。','hint'));
    card.append(dataTable(['真实材料标的','新探针就绪','暂存结果','成交笔数','费用（元）'],route.rows.map(r=>[r.symbol,fmt(r.new_intent_ready_at),'等待证据',r.trades,r.fees])));
    card.append(el('p',`以上沿 ${fmt(route.source_input_clock)} 的已存材料核查；新探针在09:36建立，未回填成盘前判断。缺证未暂存订单、未保留资金，也没有新增成交或费用。`,'experiment-note'));
    const d=el('details');d.append(el('summary','查看隔离合成账务与恢复结果'),el('p',`合成夹具记账 ${route.synthetic.filled_quantity} 股，费用 ${route.synthetic.fees.toFixed(2)} 元；当日可售 ${route.synthetic.sellable} 股。日志 ${route.synthetic.journal_events} 条，恢复重试后成交仍为1笔。`),el('p','合成交易只用于检验执行机制。真实证券资格、佣金与竞价容量仍需证据。','hint'));for(const ref of route.source_refs)d.append(sourceButton(ref));card.append(d);target.append(card);}
}
function renderMaterials(){
  const target=$('teacher-materials');target.replaceChildren();
  const data=state.teacher_materials;
  if(!data){empty(target,'此时点尚无资料目录','目录整理和实际掌握分别记录。');return;}
  for(const t of data.teachers){const card=el('article',undefined,'method');card.append(el('h3',t.name),el('p',`${t.scope.start_date} 至 ${t.scope.end_date} · ${t.scope.description}`,'hint'));
    const countDetails=el('details');countDetails.append(el('summary','查看目录统计'),dataTable(['统计口径','数量'],t.counts.map(c=>[c.label,c.value])));card.append(countDetails);
    const modalities={text:'文本',audio:'音频',image:'图像',learning:'学习'};
    for(const c of t.coverage)card.append(el('p',`${modalities[c.modality]||c.modality}：${c.status}`,'small'));
    const list=el('div');t.materials.forEach((m,index)=>{const item=el('article',undefined,'source-item');item.append(el('strong',m.title),el('p',typeof m.coverage==='string'?m.coverage:JSON.stringify(m.coverage),'small'));const a=el('a','打开本地材料','source-button');a.href='/material?teacher='+encodeURIComponent(t.id)+'&index='+index;a.target='_blank';a.rel='noopener';item.append(a);if(/^https?:\/\//.test(m.url||'')){const link=el('a','原作品页面','source-button');link.href=m.url;link.target='_blank';link.rel='noopener noreferrer';item.append(link);}list.append(item);});card.append(list,el('p',t.remaining.join('；'),'experiment-note'));target.append(card);}
}
function dataTable(headers,rows){const wrap=el('div',undefined,'table-wrap'),t=el('table'),head=el('thead'),h=el('tr');for(const v of headers)h.append(el('th',v));head.append(h);t.append(head);const body=el('tbody');for(const row of rows){const tr=el('tr');for(const v of row)tr.append(el('td',v));body.append(tr);}t.append(body);wrap.append(t);return wrap;}
function renderCompanyEvidence(){
  const target=$('company-evidence');target.replaceChildren();const report=state.company_evidence;
  if(!report)return;
  const a=report.arithmetic,total=a.product_changes.find(r=>r.id==='consolidated');
  const f=v=>v===null||v===undefined?'未知':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:4});
  const signed=v=>v===null||v===undefined?'未知':(Number(v)>0?'+':'')+f(v);
  const card=el('article',undefined,'method');
  card.append(el('h3','补证后的实际数值桥'),el('p',`2025年上半年 → 2026年上半年；金额单位：人民币千元。计算于 ${fmt(a.generated_at)}。`,'hint'));
  const equation=el('div',undefined,'metric-grid');
  for(const [name,value,detail] of [['收入变化',total.revenue_change,'当前收入减可比收入'],['减：营业成本变化',total.cost_change,'当前营业成本减可比营业成本'],['等于：毛利变化',total.gross_profit_change,'毛利额增加，毛利率同时下降']]){const item=el('section');item.append(el('h3',name),el('strong',signed(value)),el('p',detail));equation.append(item);}card.append(equation);
  card.append(dataTable(['指标','2025年上半年','2026年上半年','变化'],[
    ['毛利',f(total.prior.gross_profit),f(total.current.gross_profit),signed(total.gross_profit_change)],
    ['毛利率',f(Number(total.prior.gross_margin)*100)+'%',f(Number(total.current.gross_margin)*100)+'%',signed(total.margin_change_pp)+' 个百分点']
  ]));
  const products=el('details');products.append(el('summary','按业务查看收入、成本与毛利变化'),el('p','父项与子项相互包含，不应将下表整列相加。','hint'),dataTable(['业务','收入变化','营业成本变化','毛利变化','毛利率变化（百分点）'],a.product_changes.map(r=>[r.name,signed(r.revenue_change),signed(r.cost_change),signed(r.gross_profit_change),signed(r.margin_change_pp)])));card.append(products);
  const p=a.parent_recurring_bridge;
  card.append(methodBlock('归母与扣非的差项桥',`归母变化 ${signed(p.net_parent_change)} = 扣非归母变化 ${signed(p.recurring_parent_change)} + 非经常差项变化 ${signed(p.nonrecurring_parent_change)}。`));
  card.append(el('p',report.interpretation,'experiment-note'));
  for(const ref of report.source_refs){const button=sourceButton(ref);button.textContent=report.source_labels[ref]||'查看计算依据';card.append(button);}target.append(card);
}
function renderCompanyCash(){
  const target=$('company-cash');
  target.replaceChildren();
  const rows=state.company_cash||[];
  if(rows.length)target.append(el('h3','单季利润与经营现金'));
  const money=v=>(Number(v)/100000000).toFixed(2);
  const metrics=[['operating_cash','经营现金净额'],['sales_collected','销售收现'],['purchases_paid','采购付款'],
    ['long_asset_purchases','购建长期资产付款'],['after_long_asset_purchases','经营现金扣除购建支出']];
  for(const row of rows){
    const card=el('article',undefined,'method');
    const years=Object.keys(row.cash.quarters).sort();
    card.append(el('h3',row.issuer),
      el('p',`第三季度单季归母净利润同比 ${row.parent_profit_yoy_pct}%。现金流量表以合并口径列示，前三季度累计减半年得到单季。金额单位为亿元，付款列负值。`),
      dataTable(['指标',...years.map(y=>y+'年第三季度'),'同比差额'],
        metrics.map(([key,label])=>[label,...years.map(y=>money(row.cash.quarters[y][key])),money(row.cash.yoy_change[key])])),
      el('p',row.next_observation,'experiment-note'));
    if(row.dividend_note)card.append(methodBlock('股东分配预案',row.dividend_note));
    card.append(el('p','购建支出同时包含维持与扩张。现有报表不足以估计维持性投入、常态营运资本和股东盈余。','small'));
    for(const ref of row.source_refs)card.append(sourceButton(ref));
    target.append(card);
  }
  const expectations=state.development_reports.company_expectation;
  const dividend=state.development_reports.dividend_implementation;
  if(dividend){
    const card=el('article',undefined,'method');
    const h=dividend.H, a=dividend.A, ratio=dividend.ratio_difference;
    card.append(el('h3',dividend.issuer+'中期分红进度'),
      el('p',`股东会于 ${dividend.approved} 批准方案。H股随后更新登记日，由 ${dividend.H_previous.record_date} 改为 ${h.record_date}。`),
      dataTable(['股种','每股含税金额','除息日','登记日','预计派付日'],[
        ['A股','人民币 '+a.cash_per_share_CNY_gross_declared,a.ex_date??'未知',a.record_date??'未知',a.payment_date??'未知'],
        ['H股','港币 '+h.cash_per_share_HKD_gross,h.ex_date,h.record_date,h.payment_date]]),
      el('p','最终登记适格股数、派现总额和普通股东实际到账金额均待核。'),
      el('p',`同次分配公告列示现金分红占归母利润 ${ratio.proposal_2026_064_page2_stated_pct}%，与复算一致。半年报列示 ${ratio.H1_page62_stated_pct}%，原因待核。`,'small'));
    for(const ref of dividend.source_refs)card.append(sourceButton(ref));
    target.append(card);
  }
  if(expectations){
    const card=el('article',undefined,'method');
    card.append(el('h3','美的三季报的披露前预期'),
      dataTable(['单季指标','已披露同比','可核的事前预期','同比差额'],expectations.rows.map(r=>
        [r.label,r.actual_yoy_pct+'%',r.expected_yoy_pct??'未知',r.difference_yoy_pp??'未知'])),
      el('p',expectations.scope),el('p',expectations.next_observation,'experiment-note'));
    for(const ref of expectations.source_refs)card.append(sourceButton(ref));
    target.append(card);
  }
}
function renderGrowthCompanies(){
  const target=$('growth-companies');
  target.replaceChildren();
  for(const row of state.growth_company_cases||[]){
    const source=state.packet.sources.find(s=>s.id===row.facts_ref);
    if(!source)continue;
    const f=source.facts, q=f.actual_single_quarter, y=f.actual_nine_months;
    const yuan=v=>v==null?'未知':(Number(v)/100000000).toFixed(2);
    const card=el('article',undefined,'method');
    card.append(el('h3',row.issuer+' · 备货、订单与回款'),
      dataTable(['财报指标（亿元）','2026年第三季度','2026年前三季度'],
        [['营业收入',yuan(q.revenue),yuan(y.revenue)],['扣非归母净利润',yuan(q.parent_adjusted_profit),yuan(y.parent_adjusted_profit)],
         ['经营现金净流量',yuan(q.operating_cash),yuan(y.operating_cash)]]),
      el('p',`前三季度销售收现从上年同期 ${yuan(f.sales_collection_9m['2025'])} 亿元增至 ${yuan(f.sales_collection_9m['2026'])} 亿元。季末存货和预付增加，现有材料仍缺能与新增备货匹配的订单和回款明细。`),
      methodBlock('机构解释','山西证券将库存与预付增加解释为锁定产能。研报把收入增速的单位误写为金额，发行人列示的单季收入同比为 '+q.revenue_yoy_pct+'%。'),
      el('p',row.next_observation,'experiment-note'));
    for(const ref of row.source_refs)card.append(sourceButton(ref));
    target.append(card);
  }
  const us=state.development_reports.public_company_review;
  if(us){
    const card=el('article',undefined,'method');
    const millions=v=>(v/1000000).toFixed(3);
    card.append(el('h3',us.issuer+' · 股权薪酬与股数'),
      el('p',`${us.period}，营收 ${millions(us.revenue)} 百万美元，经营亏损 ${millions(-us.operating_income)} 百万美元。`),
      el('p',`半年股权薪酬 ${millions(us.sbc_first_half)} 百万美元，扣除首季 ${millions(us.sbc_first_quarter)}，得到二季度 ${millions(us.sbc_second_quarter)} 百万美元，占营收 ${Number(us.sbc_to_revenue_pct).toFixed(1)}%。`),
      dataTable(['股数口径','百万股'],[
        ['二季度加权平均稀释股数',millions(us.diluted_weighted_average)],
        [us.cover_date+' 已发行在外',millions(us.cover_outstanding)],
        ['第三方估值采用，取值依据待核',us.provider_shares_millions]]),
      el('p',us.interpretation,'small'));
    for(const ref of us.source_refs)card.append(sourceButton(ref));
    target.append(card);
  }
}
function renderCompany(){
  renderCompanyEvidence();
  renderCompanyCash();
  renderGrowthCompanies();
  const member=$('membership');member.replaceChildren();
  if(state.membership){const m=state.membership;member.append(el('p',`本次观察到 ${m.members.length} 个${m.industry}成员；已有日线覆盖 ${m.covered_candidate_symbols.length} 个。`,'hint'),el('p',m.scope,'small'));}
  const events=$('events');events.replaceChildren();
  if(!state.events.length)empty(events,'此时点尚无可见事件链','公开原件、研究标注和假设均受取得及生成时间约束。');
  for(const e of state.events){const card=el('article',undefined,'method');card.append(el('h3',`${e.symbol} · ${e.event.period.year}年上半年报告`));card.append(methodBlock('原预期',e.prior_expectation.explanation));const changes=e.actual_change;card.append(methodBlock('已披露变化',`营业收入同比 ${changes.revenue_growth_reported_percent}%；归母净利润同比 ${changes.parent_net_profit_growth_reported_percent}%；扣非归母净利润同比 ${changes.recurring_parent_net_profit_growth_reported_percent}%。`));card.append(methodBlock('竞争解释与归因边界',e.competing_explanations.map(x=>x.claim)),methodBlock('下一项资料',e.next_observation.required));for(const ref of e.source_refs)card.append(sourceButton(ref));events.append(card);}
  const target=$('company-results');target.replaceChildren();const model=state.company;
  if(!model)return;
  const base=model.base;
  if(base.status!=='computed'){empty(target,'当前输入不能计算',(base.reasons||[]).join('；'));return;}
  const format=v=>v===null?'未知':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
  const percent=v=>`${format(v*100)}%`;
  const period=p=>`${p.year}年${p.kind==='H1'?'上半年':'全年'}`;
  target.append(el('h3',`${base.symbol} · 收入、成本与毛利`),el('p','金额单位：人民币千元。按相同报告期间推演，不将半年数直接年化；这里只计算毛利。','hint'));
  const rows=[[period(base.base_period)+' · 披露实际',format(base.actual.total.revenue),format(base.actual.total.cost),format(base.actual.total.gross_profit),percent(base.actual.total.gross_margin)]];
  for(const f of base.forecasts)rows.push([period(f.period)+' · 假设情景',format(f.total.revenue),format(f.total.cost),format(f.total.gross_profit),percent(f.total.gross_margin)]);
  target.append(dataTable(['期间','收入','营业成本','毛利','毛利率'],rows));
  const d=base.assumptions.segments;target.append(el('p',`基准假设：国内收入增速 ${percent(d.domestic.annual_revenue_growth)}、海外 ${percent(d.overseas.annual_revenue_growth)}；毛利率年变化分别为 ${format(d.domestic.annual_gross_margin_change_pp)}、${format(d.overseas.annual_gross_margin_change_pp)} 个百分点。${base.assumptions.basis||''}`,'experiment-note'));
  const variants=[];for(const v of model.sensitivities){const r=v.result;if(r.status!=='computed')continue;const a=r.assumptions.segments,f=r.forecasts.at(-1);variants.push([`${percent(a.domestic.annual_revenue_growth)} / ${percent(a.overseas.annual_revenue_growth)}`,`${format(a.domestic.annual_gross_margin_change_pp)} / ${format(a.overseas.annual_gross_margin_change_pp)}`,format(f.total.revenue),format(f.total.gross_profit)]);}
  target.append(el('h3','完整重算的敏感性情景'),dataTable(['国内 / 海外收入增速','毛利率变化（百分点）','情景收入','情景毛利'],variants),el('p','这些是明确假设下的计算结果，不是市场共识、置信区间或交易信号。','hint'));
}
function renderMemory(){
  const target=$('memory');target.replaceChildren();
  const memory=state.memory||{items:[],feedback:[]};
  const relations={analogy:'结构类比',counterexample:'条件反例',related_unverified:'相关，关键条件待核'};
  const comparison=state.development_reports?.memory_comparison;
  const narrowed=state.development_reports?.memory_query_comparison;
  if(narrowed){
    const card=el('article',undefined,'method');
    card.append(el('h3','将问题限定为持仓与退出'),
      el('p',narrowed.description),sourceButton(narrowed.source_refs[0],'查看原始排序'));
    target.append(card);
  }
  if(comparison){
    const card=el('article',undefined,'method');
    card.append(el('h3','哪些经历能用于判断修复后的退出条件'),el('p',comparison.description,'hint'),
      dataTable(['原规则 → 候选顺位','经历','原规则','候选规则'],comparison.rows.map(r=>
        [`${r.old_rank} → ${r.new_rank}`,r.question,relations[r.old_relation],relations[r.new_relation]])),
      el('p',comparison.conclusion,'experiment-note'),sourceButton(comparison.source_refs[0],'查看比较记录'));
    target.append(card);
  }
  if(memory.query)target.append(el('p',memory.query.question||'按明确条件召回经历','hint'));
  if(!memory.items.length)empty(target,'此时点没有可召回的经历','经历标注及其依据取得后，才参与类比。');
  for(const row of memory.items){
    const c=row.experience, card=el('article',undefined,'method');
    card.append(el('span',relations[row.relation]||row.relation,'tag'),el('h3',c.question),el('p',c.interpretation));
    const conditionText=(ids)=>ids.map(id=>c.conditions.find(x=>x.id===id)?.statement||memory.query.conditions.find(x=>x.id===id)?.statement||id).join('；');
    if(row.matching_conditions.length)card.append(el('p','相同条件：'+conditionText(row.matching_conditions),'condition'));
    if(row.different_conditions.length)card.append(el('p','不同条件：'+conditionText(row.different_conditions),'condition'));
    if(row.unknown_conditions.length)card.append(el('p','仍未知：'+conditionText(row.unknown_conditions),'small'));
    card.append(el('p',textList(c.limits),'small'));
    const refs=el('details');refs.append(el('summary',`查看 ${c.source_refs.length} 项依据`));
    for(const ref of c.source_refs){const button=sourceButton(ref),source=state.packet.sources.find(x=>x.id===ref);if(source)button.textContent=`${source.author_name||'来源'} · ${fmt(source.event_at||source.acquired_at)}`;refs.append(button);}card.append(refs);
    target.append(card);
  }
  const feedback=$('feedback');feedback.replaceChildren();
  const layerNames={source:'来源与时点',extraction:'身份与语义抽取',memory:'经历检索',prompt:'提示流程',research:'研究解释与计算',strategy:'动作策略',execution:'执行规则'};
  if(!memory.feedback.length)empty(feedback,'此时点尚无可见反馈','后来取得的纠错不会出现在更早的研究中。');
  for(const item of memory.feedback){const card=el('article',undefined,'viewpoint');card.append(el('span',layerNames[item.target_layer]||item.target_layer,'tag'),el('p',item.lesson),el('p',item.outcome_status==='pending'?'市场结果仍待裁决；此条只记录数据缺口。':item.proposed_change||'保留为改进候选，尚未替换现行版本。','small'));feedback.append(card);}
}
const fmt = (v) => v ? new Date(v).toLocaleString('zh-CN',{timeZone:'Asia/Singapore',hour12:false}) : '未知';
const textList = (items) => (items||[]).map(x => typeof x==='string' ? x : x.statement || JSON.stringify(x)).join('；');
function empty(target,title,description){const d=el('div',undefined,'empty');d.append(el('strong',title),el('p',description));target.append(d);}
function sourceButton(id,label='查看原件'){const b=el('button',label,'source-button');b.type='button';b.onclick=()=>showSource(id);return b;}
function renderSourceSentiment(){
  const target=$('source-sentiment');
  target.replaceChildren();
  const report=state.development_reports?.source_sentiment;
  if(!report)return;
  const card=el('article',undefined,'method');
  card.append(el('h2','历史群聊中的情绪表达'),el('p',report.description,'hint'));
  const terms={fear:'恐惧',hesitation:'犹豫',conviction:'确信',disagreement:'分歧'};
  for(const row of report.rows.filter(r=>r.categories.length)){
    card.append(methodBlock(row.author+' · '+row.categories.map(c=>terms[c]).join('、'),
      '“'+row.span+'”　'+row.subject),sourceButton(row.source,'查看原话与引用'));
  }
  const rest=el('details');rest.append(el('summary','查看归类未知的六条表达'));
  for(const row of report.rows.filter(r=>!r.categories.length))rest.append(methodBlock(row.author,row.span),sourceButton(row.source));
  card.append(rest,el('p',report.conclusion,'experiment-note'));target.append(card);
}
function showSource(id){
  const s=state.packet.sources.find(x=>x.id===id);if(!s)return;
  $('source-title').textContent=s.author_name||'来源';
  $('source-meta').textContent=`发生：${fmt(s.event_at)}　取得：${fmt(s.acquired_at)}　生成：${fmt(s.generated_at)}`;
  $('source-text').textContent=s.text;
  const preview=$('source-image');preview.hidden=s.kind!=='chat_image';
  if(!preview.hidden){preview.alt=(s.author_name||'作者未知')+'所发原图';preview.src='/source-image?id='+encodeURIComponent(s.id)+'&cutoff='+encodeURIComponent(state.packet.cutoff);}
  else preview.removeAttribute('src');
  const audio=$('source-audio');
  audio.pause();
  audio.hidden=s.kind!=='video_audio_clip';
  if(audio.hidden)audio.removeAttribute('src');
  else audio.src='/source-audio?id='+encodeURIComponent(s.id)+'&cutoff='+encodeURIComponent(state.packet.cutoff);
  audio.load();
  $('source-location').textContent=JSON.stringify({原件:s.source_uri,定位:s.locator,引用:s.references||[],依据:s.source_refs||[],覆盖:s.coverage},null,2);
  const a=$('external-source');a.hidden=true;if(/^https?:\/\//.test(s.source_uri)){a.href=s.source_uri;a.hidden=false;}
  const refs=$('source-references');refs.replaceChildren();const linked=new Set();
  const addReference=(reference,label)=>{
    if(linked.has(reference))return;linked.add(reference);
    const target=state.packet.sources.find(x=>x.id===reference);
    if(target){
      const text=(target.text||'').trim();
      const preview=/^[\[{]/.test(text)?'':text.replace(/\s+/g,' ').slice(0,48);
      const name=target.author_name||decodeURIComponent((target.source_uri||'').split('/').pop()||'来源记录');
      const button=el('button',`${label}：${name}${preview?' · '+preview:''}`,'source-button');
      button.type='button';button.onclick=()=>showSource(reference);refs.append(button);
    }else refs.append(el('p',`${label}未在当前可见资料中。`,'hint'));
  };
  for(const reference of s.references||[])addReference(reference.source_id,'被引原话');
  for(const reference of s.source_refs||[])addReference(reference,'派生依据');
  if(!$('source-dialog').open)$('source-dialog').showModal();
  $('source-dialog').scrollTop=0;
}
$('source-dialog').addEventListener('close',()=>$('source-audio').pause());
function renderSources(){const list=$('source-list');list.replaceChildren();const q=$('search').value.trim().toLowerCase();const kind=$('source-kind').value;const sources=state.packet.sources.filter(s=>(kind==='all'||(kind==='video'?s.kind.startsWith('video'):s.kind===kind))&&(!q||`${s.author_name||''} ${s.text}`.toLowerCase().includes(q)));$('source-count').textContent=`${sources.length} / ${state.packet.sources.length} 条`;if(!sources.length)empty(list,'此范围没有可见原话','调整资料截止或清除筛选。');for(const s of sources){const article=el('article',undefined,'source-item');const meta=el('div',undefined,'source-meta');meta.append(el('span',s.author_name||'作者未知','source-author'),el('time',s.locator.start_second!==undefined?'视频 '+Number(s.locator.start_second).toFixed(1)+' 秒':fmt(s.event_at)));article.append(meta,el('p',s.text,'source-body'),sourceButton(s.id));list.append(article);}}
function renderViewpoints(){const target=$('viewpoints');target.replaceChildren();if(!state.packet.viewpoints.length)empty(target,'此时点尚无可见观点标注','原话取得后形成的标注，按生成时间进入研究。');for(const v of state.packet.viewpoints){const card=el('article',undefined,'viewpoint');const attribution=v.author_name||(typeof v.subject==='string'?v.subject:v.subject?.symbol?'研究对象：'+v.subject.symbol:'观点');card.append(el('span',labels[v.claim_type]||v.claim_type,'tag'),el('span',attribution,'small'),el('p',v.statement));if(v.conditions.length)card.append(el('p',`成立条件：${textList(v.conditions)}`,'condition'));if(v.unknowns.length)card.append(el('p',`待核：${textList(v.unknowns)}`,'small'));for(const ref of v.source_refs)card.append(sourceButton(ref));target.append(card);}const excluded=$('exclusions');excluded.replaceChildren();for(const item of state.packet.exclusions)excluded.append(el('div',`${item.id||item.object_id||''}：${item.reason||(item.reasons||[]).join('；')||JSON.stringify(item)}`,'exclusion'));}
function methodBlock(label,content){const b=el('div',undefined,'method-block');b.append(el('strong',label),el('p',typeof content==='string'?content:textList(content)));return b;}
function renderReviewQueue(){
  const target=$('review-queue');target.replaceChildren();const rows=state.review_queue||[];
  if(!rows.length){empty(target,'此时点没有已排定的核验','专题中的未完成学习仍保留各自状态。');return;}
  target.append(el('p','到检查时点后仍需读取证据并评阅，时间经过不会自动判定通过。','hint'));
  target.append(dataTable(['专题','事项','最早检查（UTC+8）','状态'],rows.map(row=>[
    row.question+(row.learner?' · '+row.learner.label:''),row.kind==='transfer_feedback'?'迁移反馈':'延迟复测',
    fmt(row.due_at),row.status==='due'?'可检查，尚未完成':'等待时点'])));
  for(const row of rows.filter(x=>x.observation_window)){
    const detail=el('details');detail.append(el('summary','迁移反馈的观察窗口'),
      el('p',`${fmt(row.observation_window.start)} 之后至 ${fmt(row.observation_window.end)}。没有后续消息时保留未知。`,'small'));
    for(const ref of row.source_refs)detail.append(sourceButton(ref));target.append(detail);
  }
}
function renderLearning(){const methods=$('methods');methods.replaceChildren();if(!state.methods.length)empty(methods,'此时点尚无可用方法','方法记录及其依据都可得后，才能进入研究。');for(const m of state.methods){if(!m.program)continue;const p=m.program;const card=el('article',undefined,'method');card.append(el('h3',p.question));const grid=el('div',undefined,'method-grid');grid.append(methodBlock('机制',p.mechanism),methodBlock('适用前提',p.premises),methodBlock('相反解释与反例',p.alternatives),methodBlock('下一项观察',p.next_observation),methodBlock('撤回条件',p.withdrawal_conditions),methodBlock('适用期限',p.horizon));card.append(grid,el('p',`当前状态：${labels[m.status]||m.status}`,'hint'));methods.append(card);}const units=$('learning-units');units.replaceChildren();if(!state.learning.length)empty(units,'此时点尚未建立学习单元','切换到当前资料查看已保存的练习与未完项目。');for(const unit of state.learning){const box=el('article',undefined,'learning-unit');box.append(el('h3',unit.question));if(unit.learner)box.append(el('p',`学习者：${unit.learner.label}`,'hint'));const stages=el('div',undefined,'stages');for(const [key,v] of Object.entries(unit.stages)){const stage=el('div',undefined,'stage');stage.append(el('strong',stageNames[key]||key),el('span',labels[v.status]||v.status));if(v.answer){const details=el('details');details.append(el('summary','查看记录'),el('p',v.answer));for(const ref of v.source_refs||[]){const source=state.packet.sources.find(s=>s.id===ref);if(source){const link=sourceButton(ref);link.textContent='依据：'+(source.author_name||'来源记录');details.append(link);}}for(const ref of v.review_refs||[])details.append(sourceButton(ref,'查看评阅依据'));if(!['no_assessment','answer_was_not_independent','frozen_before_feedback','outcome_already_known','delay_not_satisfied'].includes(v.reason))details.append(el('p','评阅：'+v.reason,'experiment-note'));stage.append(details);}stages.append(stage);}box.append(stages);units.append(box);}}
function renderExperiment(){const target=$('experiment-results');target.replaceChildren();const e=state.experiment;if(!e){$('experiment-status').textContent='尚未接入';$('experiment-description').textContent='共同市场快照与三路结果到位后显示。';return;}$('experiment-status').textContent=e.status_label||'研究信号';$('experiment-description').textContent=e.description||'';const metrics=el('div',undefined,'metric-grid');for(const [name,desc] of [['纯因子','20日动量、5日反转、20日波动'],['仅事件','带来源、时点和明确条件的事件信号'],['因子与事件','预先固定规则，共用候选与快照']]){const section=el('section');section.append(el('h3',name),el('p',desc));metrics.append(section);}target.append(metrics);if(e.rows?.length){const wrap=el('div',undefined,'table-wrap');const table=el('table');const thead=el('thead');const tr=el('tr');for(const label of ['标的','纯因子','仅事件','结合','标签状态'])tr.append(el('th',label));thead.append(tr);table.append(thead);const tbody=el('tbody');for(const row of e.rows){const tr=el('tr');for(const value of [row.symbol,row.factor_only,row.event_only,row.combined,row.label_status])tr.append(el('td',value===null||value===undefined?'待数据':typeof value==='number'?value.toFixed(4):value));tbody.append(tr);}table.append(tbody);wrap.append(table);target.append(wrap);}for(const note of e.notes||[])target.append(el('p',note,'experiment-note'));}
async function load(cutoff){$('apply').disabled=true;$('status').className='status';$('status').textContent='正在按截止读取…';try{const res=await fetch('/api/state'+(cutoff?'?cutoff='+encodeURIComponent(cutoff):''));const data=await res.json();if(!res.ok)throw new Error(data.error||'读取失败');state=data;latestCutoff=data.latest_cutoff;$('title').textContent=data.title;$('description').textContent=data.description;$('cutoff').value=new Date(new Date(data.packet.cutoff).getTime()+8*3600000).toISOString().slice(0,19);$('availability').textContent='按系统实际取得与记录生成时间读取';$('built-at').textContent=`资料整理于 ${fmt(data.built_at)}`;$('status').textContent=`可见来源 ${data.packet.sources.length} 条，观点 ${data.packet.viewpoints.length} 项，截止之外 ${data.packet.exclusions.length} 项。`;renderSources();renderViewpoints();renderSourceSentiment();renderLearning();renderReviewQueue();renderMemory();renderCompany();renderMaterials();renderExperiment();renderResearchRuns();renderDecisionPressure();renderSimulation();renderOpeningExecution();renderL1Execution();renderDevelopment();renderOutcomes();renderJudgments();renderPropagations();renderModelSelection();}catch(error){$('status').textContent=`读取失败：${error.message}。请检查本地服务和资料路径后重试。`;$('status').className='status error';}finally{$('apply').disabled=false;}}
$('cutoff-form').onsubmit=(event)=>{event.preventDefault();load($('cutoff').value+'+08:00');};$('latest').onclick=()=>load();$('source-kind').onchange=()=>{if(state)renderSources();};$('search').oninput=()=>{if(state)renderSources();};$('close-source').onclick=()=>$('source-dialog').close();for(const button of document.querySelectorAll('.tab'))button.onclick=()=>{for(const b of document.querySelectorAll('.tab')){const on=b===button;b.classList.toggle('active',on);if(on)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');$(b.dataset.panel).hidden=!on;}};load();
