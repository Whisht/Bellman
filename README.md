# 强化学习笔记：贝尔曼方程的完整推导

> Some Derivations for Bellman-Equation from the naive probability. 一些从基本概率论出发的贝尔曼方程推导

从概率论基础与马尔可夫决策过程（MDP）的基本定义出发，系统推导强化学习中的两组核心方程：**贝尔曼期望方程**与**贝尔曼最优方程**。全文使用 [Typst](https://typst.app/) 排版。

📄 **成品 PDF**：见 [Releases](../../releases)（由 GitHub Actions 构建）　｜　📝 **源文件**：[`main.typ`](./main.typ)

## 内容概览

| 章节 | 主题                                                                             |
| ---- | -------------------------------------------------------------------------------- |
| 1    | 马尔可夫决策过程与基本记号（折扣回报 $G_t$、状态价值 $v_\pi$、动作价值 $q_\pi$） |
| 2    | 数学预备知识：概率公理 P1–P14 与 MDP 三条核心引理                                |
| 3    | 贝尔曼期望方程（条件期望形式：先单步桥接 $v_\pi \leftrightarrow q_\pi$，后自递推）|
| 4    | 贝尔曼期望方程（显式展开形式、等价写法与 $p(g \mid s) \neq p(g)$ 误区辨析）       |
| 5    | 贝尔曼最优方程（条件期望形式、显式展开形式、矩阵解析解与压缩映射不动点）         |
| 6    | 期望值估计与价值估计方法（不动点迭代 / 值迭代、蒙特卡洛、Robbins-Monro 与 TD 系列，覆盖 $v$ 与 $q$；补丁一：重要性采样；补丁二：期望换最大值；补丁三：截断重要性采样） |
| 7    | 策略梯度：不解方程、直接对期望回报求导（策略梯度定理及其完整证明、REINFORCE、基线与优势、Actor-Critic、GAE、与贝尔曼方程的边界、TRPO / PPO / DDPG / TD3 / SAC 的病灶与代价；LLM RLVR 算法族 GRPO / DAPO / GSPO / DCPO 在同一裁剪外壳上的四代修补） |
| 8    | 方程结构定性、强化学习算法关联谱系与工程选型（复杂度对比、算法谱系图、选型建议） |

笔记覆盖状态价值与动作价值之间的四类递推关系（$v \to v$、$q \to v$、$v \to q$、$q \to q$），每一步推导都标注所依据的性质或引理，并区分两种等价的写法：

- **条件期望形式**：结构紧凑，便于推导时序差分（TD）等采样算法。
- **显式展开形式**：直接使用环境模型 $p(s', r \mid s, a)$ 与策略 $\pi(a \mid s)$ 求和，对应动态规划。

## 编译

需要 [Typst](https://github.com/typst/typst) 0.15 或更新版本：

```bash
typst compile main.typ bellman-notes.pdf

# 运行架构、记号、排版与编译校验（含单元测试）
python3 scripts/check.py
python3 -m unittest discover -s tests -v

# 边改边预览
typst watch main.typ bellman-notes.pdf
```

### 字体

排版使用下列字体，缺失时 Typst 会回退到系统字体，版式可能略有不同：

- 西文与公式：New Computer Modern（Typst 自带）
- 中文正文：思源宋体 Source Han Serif SC（回退到 Songti SC）
- 标题：思源黑体 Source Han Sans SC（回退到 PingFang SC）

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `main.typ` | 笔记源文件，样式定义在文件开头 |
| `bellman-notes.pdf` | 本地编译产物（不入库，成品以 Releases 为准） |
