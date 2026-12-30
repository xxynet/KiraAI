export function isAsciiToken(token: string): boolean {
  return !/[^\x00-\x7f]/.test(token)
}
