// 登录凭证与用户信息持久化：localStorage，key 与字段仅供 auth 相关模块使用
const KEY = 'tf_auth'

export function getAuth() {
  try {
    return JSON.parse(localStorage.getItem(KEY) || 'null')
  } catch {
    return null
  }
}

export function saveAuth(auth) {
  localStorage.setItem(KEY, JSON.stringify(auth))
}

export function clearAuth() {
  localStorage.removeItem(KEY)
}
