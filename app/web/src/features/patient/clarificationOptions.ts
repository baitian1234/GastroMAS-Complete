const EXCLUSIVE_LABELS = new Set([
  '以上均无',
  '均无',
  '都没有',
  '不知道',
  '不清楚',
  '不确定',
  '未知',
  '记不清',
  '无法回答',
])

export function isExclusiveClarificationOption(option: string): boolean {
  return EXCLUSIVE_LABELS.has(option)
}

export function normalizeClarificationSelection(options: string[], selected: string[]): string[] {
  const selectedSet = new Set(selected)
  return options.filter((option) => selectedSet.has(option))
}

export function toggleClarificationOption(
  selected: string[],
  option: string,
  checked: boolean,
  options: string[],
): string[] {
  const current = normalizeClarificationSelection(options, selected)
  if (!checked) return current.filter((item) => item !== option)
  if (!options.includes(option)) return current
  if (isExclusiveClarificationOption(option)) return [option]
  return normalizeClarificationSelection(
    options,
    [...current.filter((item) => !isExclusiveClarificationOption(item)), option],
  )
}

export function serializeClarificationSelection(options: string[], selected: string[]): string {
  return normalizeClarificationSelection(options, selected).join('、')
}
