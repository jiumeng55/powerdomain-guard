# PowerDomain Guard 验收测试报告

#嘉立创EDA AI生态热身赛

- 生成时间：2026-12-31T11:17:23
- 场景化验收案例：通过 **9/9**
- 按目标权重计算的完成度：**100.0%**（赛事要求 ≥80%）
- 单元测试方法数：**23**（赛事要求 ≥3）

## 立项目标对照表

| 案例编号 | 目标项 | 预期结果 | 实测结果 | 权重 | 是否达标 |
| --- | --- | --- | --- | --- | --- |
| TC-01 | 离线 .eprj3 解析与官方 CLI 基准网表一致性 | 5 个工程（含非定制真实练习板 E）离线重建引脚网络与官方 getNetlistFile 完全一致（0 引脚差异） | A: 离线60脚/官方60脚, 差异0；B: 离线40脚/官方40脚, 差异0；C: 离线58脚/官方58脚, 差异0；D: 离线61脚/官方61脚, 差异0；E: 离线100脚/官方100脚, 差异0 | 8% | ✅ 通过 |
| TC-02 | 正确电源设计负样本 C 全工况零误报 | 5 个供电工况下倒灌风险 0 条，误报率 0%（立项指标 ≤10%） | 工况数 5，倒灌风险 0 条，误报率 0/5 工况 = 0.0% | 12% | ✅ 通过 |
| TC-03 | 正样本跨域上拉/桥接/推挽倒灌核心缺陷检出 | 核心缺陷检出率 ≥90%（ground_truth 共 8 项） | 检出 8/8，检出率 100.0%，漏检 0 项 | 20% | ✅ 通过 |
| TC-04 | 跨域上拉改轨与桥接隔离闭环修复复验 | 自动修复目标消除率 =100%，各负载 IC 正常供电来源连通性 100% 保持 | A 消除率 100.0%、B 消除率 100.0%；正常供电连通保持=True | 16% | ✅ 通过 |
| TC-05 | 不可自动修复项边界诚实标注（推挽电平转换人工建议） | CH340 5V 推挽倒灌必须给出电平转换/限流建议且不标记为 auto_supported | 涉及 U1 的发现 2 条，全部 auto_supported=False 且含电平转换建议=True | 5% | ✅ 通过 |
| TC-06 | 工程快照备份与哈希校验回滚 | 被改写的工程文件经快照恢复后 SHA256 逐文件完全一致 | rollback_exact_hash_match=True | 4% | ✅ 通过 |
| TC-07 | 全量单元测试套件一键回归（≥3 个可运行测试案例） | 测试案例数 ≥3 且 failures=0、errors=0 | 运行 23 个测试方法，failures=0，errors=0 | 15% | ✅ 通过 |
| TC-08 | EN 分压阈值计算与跨电源域 EN/PG 级联供电依赖核查 | 100k/10k EN 分压算出 V_EN≈0.45V 并告警；识别电池 LDO 的 EN 错拉 USB；拔 USB 触发级联掉电倒灌而 USB 在位时零倒灌 | EN 规则命中 2/2，分压计算 V_EN=0.455V；动态反事实校验：D/BOTH_POWERED/+3V3_BAT倒灌0条；E/BAT_ONLY_NO_USB/+5V倒灌0条 | 12% | ✅ 通过 |
| TC-09 | 非定制真实练习板 E 的 Boost/电感/开关电源路径建模（防过拟合） | 从 22k/3kΩ 反馈分压计算 Boost 5.0V 输出；电池单供电时 +5V 正常建立 5.0V；无定制命名网络板 0 误报 | E 共 36 器件，电池单供电下 +5V 带电 5.00V，告警 0 条 | 8% | ✅ 通过 |

## 各案例复现命令

### TC-01 离线 .eprj3 解析与官方 CLI 基准网表一致性
```bash
python -m unittest tests.test_eprj3_parser -v
```

### TC-02 正确电源设计负样本 C 全工况零误报
```bash
python scripts/run_case_suite.py（案例2：运行 C 的 5 种供电工况）
```

### TC-03 正样本跨域上拉/桥接/推挽倒灌核心缺陷检出
```bash
python scripts/run_case_suite.py（案例3：对照 ground_truth.json）
```

### TC-04 跨域上拉改轨与桥接隔离闭环修复复验
```bash
python scripts/run_case_suite.py（案例4：verify_offline_fix 重读补丁后网表）
```

### TC-05 不可自动修复项边界诚实标注（推挽电平转换人工建议）
```bash
python -m unittest tests.test_fix_loop.TestFixLoop.test_fixture_b_auto_and_manual_boundary -v
```

### TC-06 工程快照备份与哈希校验回滚
```bash
python -m unittest tests.test_fix_loop.TestFixLoop.test_snapshot_restore_integrity -v
```

### TC-07 全量单元测试套件一键回归（≥3 个可运行测试案例）
```bash
python -m unittest discover -s tests -v
```

### TC-08 EN 分压阈值计算与跨电源域 EN/PG 级联供电依赖核查
```bash
python -m unittest tests.test_en_and_boost -v
```

### TC-09 非定制真实练习板 E 的 Boost/电感/开关电源路径建模（防过拟合）
```bash
python -m unittest tests.test_en_and_boost.TestEnAndBoost.test_boost_output_from_fb_divider_and_switch_inductor_path -v
```

## 真实桌面客户端在线闭环修复证据（附加）

离线复验之外，仓库 `scripts/live_verify.py` 还在嘉立创EDA专业版桌面客户端上真实执行了 Source API 改网/删除桥接与快照回滚：

- 结果摘要：仓库夹具未被改动 `True`
- 工程 A：在线修复成功 `True`、自动目标消除率 100%、DRC error/fatal 前/后 `0/0`、快照恢复哈希一致 `True`
- 工程 B：在线修复成功 `True`、自动目标消除率 100%、DRC error/fatal 前/后 `0/0`、快照恢复哈希一致 `True`
