// 颜色令牌。与 styles/main.css 中的 CSS 变量一一对应，测试检查两者一致并检查对比度（UI9-A11Y-05）。

export const COLORS = {
  text: '#1d2b36',
  muted: '#536873',
  background: '#ffffff',
  surface: '#eef3f5',
  border: '#71848e',
  primary: '#115f59',
  onPrimary: '#ffffff',
  danger: '#a6322b',
  warningText: '#70400b',
  warningBg: '#fff3db',
  simulatedText: '#5c408e',
  simulatedBg: '#eee8f8',
  successText: '#145f3c',
  successBg: '#e7f4eb',
} as const

export type ColorName = keyof typeof COLORS

/** 文字与背景的组合，WCAG AA 正文要求对比度 ≥ 4.5。 */
export const TEXT_PAIRS: readonly [ColorName, ColorName][] = [
  ['text', 'background'],
  ['text', 'surface'],
  ['muted', 'background'],
  ['muted', 'surface'],
  ['primary', 'background'],
  ['onPrimary', 'primary'],
  ['danger', 'background'],
  ['warningText', 'warningBg'],
  ['simulatedText', 'simulatedBg'],
  ['successText', 'successBg'],
]

/** 非文字界面元素（输入框边框、焦点框）与背景，WCAG 1.4.11 要求对比度 ≥ 3。 */
export const UI_PAIRS: readonly [ColorName, ColorName][] = [
  ['border', 'background'],
  ['border', 'surface'],
  ['primary', 'background'],
]
