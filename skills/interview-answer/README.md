# interview-answer

面试现场的回答助手：面试官一问，先在本地查出题型、回答骨架、打磨过的回答和相关档案，再交给常驻模型写成能念的一句话。

## 用法
```
ia.py ctx "问题" --role ai|quant|research|general   # 这一题的提示材料（毫秒级，不调模型）
ia.py system --role ai                              # 开场的常驻系统提示：原则 + 基本信息 + 经历目录
ia.py list / ia.py check                            # 列出打磨过的回答 / 检查档案格式
ia.py gaps                                          # 还缺本人确认或补充的地方
python3 test_ia.py                                  # 回归检查
sim_live.py 输出.md vinterview '{"jd_text":"…"}' 问题.txt   # 文字版实测：走真实面试模式，记首字延迟
```
Python 里：`import ia; ia.as_text(ia.context(q, role))`、`ia.system(role, note)`。

## 组成
- `skeletons.md`：8 类问题的触发词和骨架（公开，不含个人信息）
- `ia.py`：检索；`~/data/interview-kb`（环境变量 INTERVIEW_KB 可改）是个人档案，**只在本机，绝不进仓库**
- 档案格式：`projects/*.md` 开头写 `- id / 关键词 / 适合 / 归属 / 主讲`；`answers/*.md` 每条 `## 问法 | 另一种问法`，下面写 `- 类型 / 岗位 / 关键词 / 档案 / 待补`，再写正文（待补只给本人看，不进提示）

## 注意
- 对方规定不许用外部辅助的场次：通话背景里写上这条，`system()` 会关掉提示。这种场次只能赛前练
- 对方问有没有用 AI 或看稿：不给否认的话，只提示本人如实回答
- 档案里没有的经历不编；归属是 AI 或队友的照实说
- 接入方：callcue 的 brain.py（interview、vinterview 两种模式）
