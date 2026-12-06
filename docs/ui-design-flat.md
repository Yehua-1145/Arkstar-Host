# Arkstar 控制台 · 扁平圆角规范 v1

## 1. 色彩
- 页面底：`#0f1419`
- 卡片底：`#161f25` / `#1b262d`
- 主色 teal：`#2ad4a6`（深色文字用 `#062b22`）
- 文字：主 `#e8eef2`，次 `#9aa7b0`，弱 `#66757f`
- 危险：`#ff6b6b`；警告：`#e8b84b`
- 状态色只用于文字/小圆点，不做大面积背景

## 2. 圆角
- 卡片：20px
- 按钮：14px
- 输入框：14px
- 胶囊 / 标签：999px
- 头像 / 图标容器：12px

## 3. 边框（扁平核心）
- 只用 1px 低透明度描边：`rgba(255,255,255,.08)`
- 强调描边：`rgba(42,212,166,.45)`
- **禁止**：`box-shadow`、`backdrop-filter`、`filter`、`blur`、渐变背景
- 分隔线：1px `rgba(255,255,255,.06)`，不用阴影制造层级

## 4. 间距与字阶
- 间距只用：4 / 8 / 12 / 16 / 24
- 页面左右留白 16px；卡片内边距 16px；组间距 24px
- 标题 18px / 600；正文 14px；辅助 12px
- 行高：标题 1.35，正文 1.6，辅助 1.5

## 5. 交互
- 按钮按下：`transform:scale(.97)`，150ms ease
- 页面切换：只做 `opacity` 淡入 180ms
- 只允许对 `transform` / `opacity` 做过渡
- **禁止** 对 `height` / `width` / `max-height` / `left` 做过渡
- 开关滑块用 `transform:translateX`，不用 left 动画

## 6. 图标
- 线性图标统一 1.5px 描边、圆头圆角
- 尺寸 18 / 20 / 24 三档；颜色跟随文字或 teal
- 不引入图标字体或第三方依赖

## 7. 组件规则
- 顶栏：纯色底 + 1px 下边框；状态用文字 + 7px 圆点
- 底部 tab：纯色底 + 1px 上边框；选中 teal，未选文字次色
- 胶囊导航：透明底 + 1px 描边；选中 teal 描边 + 14% teal 底
- 主按钮：teal 纯色；次按钮：透明/卡片底 + 1px 描边；危险按钮：红描边 + 红字
- 输入框：`#111a20` 底 + 1px 描边；聚焦 teal 描边
- 列表行：无卡片嵌套，用 1px 分隔线；行高 ≥48px
- 开关：46×26 轨道，teal 开启；白色 20px 滑块
- 徽章 / 标签：999px 胶囊，11px 字，低透明度底色
- 空状态：居中、12px 次色文字、24px 内边距，不使用插画

## 8. Motion（运动系统）
- 时长：fast 200ms / base 320ms / slow 380ms / modal 300ms
- 缓动变量：
  - `--ease-standard: cubic-bezier(.2,0,0,1)` 常规进出
  - `--ease-enter: cubic-bezier(.22,1,.36,1)` 进场，快出慢停
  - `--ease-exit: cubic-bezier(.4,0,1,1)` 退场
  - `--ease-spring: cubic-bezier(.34,1.56,.64,1)` 轻微回弹
- 只允许动 `transform` / `opacity`；禁止 `height` / `width` / `top` / `left` / `box-shadow` / `filter`
- **方向性切换（轻量版）**：目标 tab/分组索引更大 → 新页从右侧 `translateX(+8px)→0` 进入；更小 → 从左侧 `-8px→0` 进入；同时 opacity 0.75→1，旧页立即 display:none
- 先显示新页并设起始位移，强制一帧后再加 `motion-slide` 过渡类；结束后立即移除行内 transform/opacity
- 页面/分组 slide 240ms enter；按钮按压 `scale(.97)` 150ms；卡片按 30ms stagger，最多前 4 张
- 胶囊选中：背景 `scaleX` + spring 320ms；文字颜色 200ms
- 列表新行只做 opacity 200ms；弹窗/Toast `scale(.96→1)+opacity` 300ms
- `#main` 禁止 transition；`prefers-reduced-motion: reduce` 下全部动画/过渡时长为 0

## 9. 性能约束
- 列表项：`contain: content`
- 长列表只渲染当前页；避免整块 innerHTML 重建
- 轮询统一入口，页面不可见时停止
- 进度条用 `transform:scaleX`，不用 width 动画
