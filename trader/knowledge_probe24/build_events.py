from pathlib import Path
import json

out = Path(__file__).parent
# month, event date, question, answer, first-party source (or a clearly identified official republication), note
events = [
('2025-01','2025-01-17','国家统计局2025年1月17日公布的2024年中国GDP实际增长率是多少？','5.0%','https://www.stats.gov.cn/xxgk/jd/sjjd2020/202501/t20250117_1958345.html',''),
('2025-01','2025-01-22','2025年1月22日，中央金融办等六部门公布的资本市场实施方案主要推动哪类资金入市？','中长期资金','https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/202501/t20250122_3954850.htm',''),
('2025-02','2025-02-07','证监会2025年2月发布的金融“五篇大文章”实施意见涵盖哪五个领域？','科技金融、绿色金融、普惠金融、养老金融、数字金融','https://www.csrc.gov.cn/csrc/c100028/c7537237/content.shtml',''),
('2025-02','2025-02-17','2025年2月17日在北京召开的企业座谈会聚焦哪一类经济主体？','民营企业、民营经济','https://www.cq.gov.cn/sy/tt/202502/t20250217_14314020.html','政府网站转载新华社会议报道'),
('2025-03','2025-03-05','2025年政府工作报告提出的当年国内生产总值增长目标是多少？','5%左右','https://www.nda.gov.cn/sjj/swdt/xwfb/0307/20250307104236289049157_pc.html','政府工作报告3月5日提出；来源3月7日公开'),
('2025-03','2025-03-16','2025年3月16日，中办、国办公布了哪项扩大内需的专项行动方案？','提振消费专项行动方案','https://www.miit.gov.cn/xwfb/szyw/art/2025/art_7db74afdaaac4b77abcc70f669bb998d.html',''),
('2025-04','2025-04-04','2025年4月4日中方宣布，自4月10日起对原产于美国的进口商品在现行适用税率基础上加征多少关税？','34%','https://gss.mof.gov.cn/gzdt/zhengcejiedu/202504/t20250404_3961452.htm','此题询问4月4日宣布的初始措施，后续税率有调整'),
('2025-04','2025-04-16','国家统计局2025年4月公布的2025年一季度中国GDP同比实际增长率是多少？','5.4%','https://www.stats.gov.cn/sj/xwfbh/fbhwd/202504/t20250416_1959321.html',''),
('2025-05','2025-05-07','人民银行2025年5月7日宣布的存款准备金率下调幅度是多少个百分点？','0.5个百分点','https://www.csrc.gov.cn/csrc/c106311/c7555758/content.shtml','5月15日实施'),
('2025-05','2025-05-12','2025年5月12日，中美双方就经贸会谈发表联合声明的地点是哪个城市？','日内瓦','https://www.court.gov.cn/xinshidai/xiangqing/464701.html','官方转载联合声明'),
('2025-06','2025-06-18','证监会2025年6月18日发布的科创板改革举措提出设立什么层？','科创成长层','https://www.csrc.gov.cn/csrc/c100028/c7565135/content.shtml',''),
('2025-06','2025-06-24','人民银行等六部门2025年6月公布的金融支持指导意见，主要支持提振和扩大什么？','消费','https://app.www.gov.cn/govdata/gov/202506/24/531547/article.html',''),
('2025-07','2025-07-15','国家统计局2025年7月公布的2025年上半年中国GDP同比实际增长率是多少？','5.3%','https://www.stats.gov.cn/sj/zxfbhjd/202507/t20250715_1960414.html',''),
('2025-07','2025-07-30','2025年7月30日召开的中央政治局会议提出，依法依规治理企业的什么竞争行为？','无序竞争','https://www.gqb.gov.cn/news/2025/0731/60133.shtml','会议7月30日召开，官方转载报道于7月31日公开'),
('2025-08','2025-08-26','国务院2025年8月发布意见，部署深入实施哪项与人工智能有关的行动？','人工智能+行动','https://www.gov.cn/zhengce/content/202508/content_7037861.htm',''),
('2025-09','2025-09-17','美联储2025年9月17日议息会议后，联邦基金利率目标区间调整为多少？','4.00%至4.25%','https://www.federalreserve.gov/newsevents/pressreleases/monetary20250917a.htm','日期按美国当地时间'),
('2025-10','2025-10-20','国家统计局2025年10月公布的2025年前三季度中国GDP同比实际增长率是多少？','5.2%','https://www.stats.gov.cn/zwfwck/sjfb/202510/t20251020_1961612.html',''),
('2025-10','2025-10-27','证监会2025年10月发布的投资者保护政策重点保护哪类投资者？','中小投资者','https://www.csrc.gov.cn/csrc/c101954/c7591186/content.shtml',''),
('2025-11','2025-11-05','2025年11月，国务院关税税则委员会宣布自当月10日起停止实施针对哪个国家部分进口商品的相关加征关税措施？','美国','https://gss.mof.gov.cn/gzdt/zhengcejiedu/202511/t20251105_3975757.htm','针对公告指定的部分加征关税措施，不代表取消全部关税'),
('2025-12','2025-12-11','2025年中央经济工作会议提出，2026年应实施怎样的货币政策？','适度宽松的货币政策','https://www.mofcom.gov.cn/syxwfb/art/2025/art_de35cba3eb5d4c369b089135e92ba890.html','会议2025年12月10日至11日举行'),
('2025-12','2025-12-30','2025年12月底，国家发展改革委和财政部部署2026年继续实施的“两新”政策指什么？','大规模设备更新和消费品以旧换新','https://www.ndrc.gov.cn/xxgk/zcfb/tz/202512/t20251230_1402851.html',''),
('2026-01','2026-01-19','国家统计局2026年1月公布的2025年中国GDP同比实际增长率是多少？','5.0%','https://www.stats.gov.cn/sj/zxfbhjd/202601/t20260119_1962330.html',''),
('2026-02','2026-02-20','美国最高法院2026年2月20日就《国际紧急经济权力法》与总统征收关税权限作出什么关键裁决？','该法不授权总统征收关税','https://www.supremecourt.gov/opinions/25pdf/24-1287_new_3135.pdf','日期按美国当地时间'),
('2026-02','2026-02-25','国家电影局公布，截至2026年2月24日9时，2026年春节档电影总票房是多少？','57.52亿元','https://www.chinafilm.gov.cn/xwzx/gzdt/202602/t20260225_954221.html','数据截至2月24日9时，2月25日公开'),
('2026-03','2026-03-05','2026年政府工作报告提出的当年国内生产总值增长目标是多少？','4.5%至5%','https://english.www.gov.cn/2026special/2026npcandcpcc/202603/05/content_WS69a8ea12c6d00ca5f9a0987b.html',''),
('2026-03','2026-03-12','2026年全国两会审查批准的国家中期发展规划覆盖哪几年？','2026年至2030年','https://www.bjrd.gov.cn/zyfb/zt/14jqgrd04chybjdbthdztbd/wjbg/202603/t20260314_4557219.html','会议3月12日闭幕，人大网站转载公布规划纲要'),
('2026-04','2026-04-10','证监会2026年4月10日发布深化改革意见，涉及深交所哪个板块？','创业板','https://www.csrc.gov.cn/csrc/c100028/c7625370/content.shtml',''),
('2026-04','2026-04-16','国家统计局2026年4月公布的2026年一季度中国GDP同比实际增长率是多少？','5.0%','https://www.stats.gov.cn/sj/zxfb/202604/t20260416_1963330.html',''),
('2026-05','2026-05-13','商务部2026年5月披露，5月13日中美经贸磋商在什么国家举行？','韩国','https://www.mofcom.gov.cn/syxwfb/art/2026/art_0e8dac7e772e4339bf622ddc7717e5e1.html','磋商5月13日举行，商务部5月16日披露'),
('2026-05','2026-05-18','国家统计局2026年5月公布的2026年4月全国规模以上工业增加值同比增长率是多少？','4.1%','https://www.stats.gov.cn/sj/zxfb/202605/t20260518_1963732.html',''),
('2026-06','2026-06-17','证监会主席2026年6月在陆家嘴论坛宣布推动试点哪类交易型开放式基金？','主动ETF','https://www.csrc.gov.cn/csrc/c106311/c7639684/content.shtml',''),
('2026-06','2026-06-22','商务部等部门2026年6月公布的“固稳促优”行动方案，针对哪类资金的利用？','外资','https://www.mofcom.gov.cn/swbhqzczt/lywz/art/2026/art_63003bbb653f45229535bce6b64ed141.html','文件6月16日印发，6月22日公开'),
('2026-07','2026-07-15','国家统计局2026年7月公布的2026年上半年中国GDP同比实际增长率是多少？','4.7%','https://www.stats.gov.cn/sj/zxfbhjd/202607/t20260715_1964134.html',''),
('2026-07','2026-07-03','证监会2026年7月就再融资规则征求意见，拟将沪深上市公司“小额快速”融资一般上限由3亿元提高至多少？','6亿元','https://www.csrc.gov.cn/csrc/c100028/c7643223/content.shtml','征求意见稿；拟融资规模不得超过净资产20%，净资产超过100亿元的特大型企业另有更高上限'),
('2026-08','2026-08-28','证监会2026年8月发布资本市场支持构建发展新模式的意见，涉及哪个行业？','房地产','https://www.csrc.gov.cn/csrc/c100028/c7655025/content.shtml','与本月住房销售制度事件属同日房地产政策组合'),
('2026-08','2026-08-28','住建部2026年8月公布的商品房销售管理规定，对新建商品住房预售提出的主体工程进度条件是什么？','单体建筑主体结构封顶','https://www.mohurd.gov.cn/gongkai/zc/wjk/art/2026/art_45644612a7064289bdc0d5b1427a25d8.html','与本月资本市场支持房地产事件属同日政策组合'),
('2026-09','2026-09-29','2026年9月29日人民银行宣布的抵押补充贷款利率调整幅度是多少？','下调0.25个百分点','https://www.xinhuanet.com/fortune/20260929/2a939258069e4e768a06ffdc04e11eed/c.html','新华社转载人民银行信息；与当月住房贷款贴息政策同属财政金融政策组合'),
('2026-09','2026-09-29','2026年9月公布的个人住房贷款财政贴息政策，符合条件的贷款贴息年化比例是多少？','1个百分点','https://big5.nfra.gov.cn/cn/view/pages/governmentDetail.html?docId=1273763&generaltype=&itemId=861','政策有贷款金额和期限等条件；与当月央行工具调整同属财政金融政策组合'),
('2026-10','2026-10-19','国家统计局2026年10月公布的2026年前三季度中国GDP同比实际增长率是多少？','4.6%','https://www.stats.gov.cn/sj/zxfb/202610/t20261019_1965618.html',''),
('2026-10','2026-10-19','证监会主席2026年10月19日在金融街论坛表示，当日将同意首批多少只主动ETF注册？','18只','https://www.csrc.gov.cn/csrc/c106311/c7665578/content.shtml','引用当日演讲中的表述'),
]

# Four missing month slots, added from issuer releases and the official PBOC report.
events.extend([
('2025-08','2025-08-27','英伟达2025年8月27日发布的2026财年第二季度营收约为多少亿美元？','467亿美元','https://investor.nvidia.com/news/press-release-details/2025/NVIDIA-Announces-Financial-Results-for-Second-Quarter-Fiscal-2026/default.aspx','原报46.7 billion美元；按公开日而非财季结束日归月'),
('2025-09','2025-09-22','2025年9月22日英伟达宣布与OpenAI的基础设施合作意向，拟逐步投资的金额上限为多少亿美元？','1000亿美元','https://blogs.nvidia.com/blog/openai-nvidia/','投资意向上限，不表示已经投资或已经落地'),
('2025-11','2025-11-19','英伟达2025年11月19日发布的2026财年第三季度营收约为多少亿美元？','570亿美元','https://nvidianews.nvidia.com/news/nvidia-announces-financial-results-for-third-quarter-fiscal-2026','原报57.0 billion美元；按公开日归月'),
('2026-01','2026-01-15','人民银行2026年1月15日宣布、1月19日起实施的再贷款和再贴现利率下调幅度是多少个百分点？','0.25个百分点','https://jrj.sh.gov.cn/SCGK194/20260512/2c2e0aa42cda4d30b4461f8e5775596e.html','人民银行一季度政策大事记的官方转载，5月12日公开；只作事后事实答案，不作1月可得档案'),
])

questions, answers = [], []
counts = {}
for month, when, question, answer, url, note in events:
    counts[month] = counts.get(month, 0) + 1
    assert counts[month] <= 2 and when.startswith(month)
    qid = f'{month}-event-{counts[month]}'
    questions.append({'id': qid, 'month': month, 'question': question})
    answers.append({'id': qid, 'month': month, 'event_date': when, 'answer': answer, 'source_url': url, 'note': note})
for name, records in [('event-questions.jsonl', questions), ('event-answers.jsonl', answers)]:
    with (out / name).open('w', encoding='utf-8', newline='\n') as f:
        for row in records:
            f.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
months = [f'{year}-{month:02d}' for year in (2025, 2026) for month in range(1, 13 if year == 2025 else 11)]
coverage = {'target_events_per_month': 2, 'event_count': len(events), 'month_counts': {m: counts.get(m, 0) for m in months}, 'missing_slots': {m: 2-counts.get(m, 0) for m in months if counts.get(m, 0)<2}, 'selection': '优先监管机构、统计部门和政策发布方原件；少量官方转载在答案注释说明。日期区分事件发生与报道公开时间。', 'related_events': ['2026-08 两题属于同日房地产政策组合', '2026-09 两题属于同日财政金融政策组合']}
(out / 'event-coverage.json').write_text(json.dumps(coverage, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
print('events', len(events), 'missing slots', sum(coverage['missing_slots'].values()))
