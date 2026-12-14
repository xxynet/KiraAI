export function getAvailableName(baseName: string, existingNames: string[]): string {
  const occupiedNames = new Set(existingNames)
  let name = baseName
  for (let suffix = 2; occupiedNames.has(name); suffix++) {
    name = `${baseName}-${suffix}`
  }
  return name
}
