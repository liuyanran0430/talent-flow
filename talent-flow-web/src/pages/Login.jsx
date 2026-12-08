import { useState } from 'react'
import Icon from '../components/Icon'
import { useApp } from '../context/AppContext'
import { API_BASE, apiFetch } from '../utils/api'

export default function Login() {
  const { login } = useApp()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const submit = async (e) => {
    e.preventDefault()
    if (!username.trim() || !password || loading) return
    setLoading(true)
    setError('')
    try {
      const res = await apiFetch(`${API_BASE}/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: username.trim(), password }),
      })
      const json = await res.json()
      if (!res.ok) throw new Error(json.detail || '登录失败')
      login(json.data.token, json.data.user)
    } catch (err) {
      setError(err.message === 'Failed to fetch' ? '无法连接服务，请确认后端已启动' : err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-slate-100 p-4">
      <div className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white shadow-sm p-8">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-xl bg-cyan-500 text-slate-950 flex items-center justify-center shadow-lg shadow-cyan-500/20">
            <Icon icon="solar:users-group-rounded-bold" width={24} />
          </div>
          <div>
            <div className="text-lg font-bold text-slate-900">TalentFlow</div>
            <div className="text-xs text-slate-500 mt-0.5">智能招聘中台</div>
          </div>
        </div>
        <form onSubmit={submit} className="mt-7 space-y-4">
          <div>
            <label className="text-xs font-medium text-slate-500">用户名</label>
            <input
              autoFocus
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="请输入用户名"
              autoComplete="username"
              className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none placeholder:text-slate-400 focus:border-cyan-500 focus:ring-2 focus:ring-cyan-100"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-slate-500">密码</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="请输入密码"
              autoComplete="current-password"
              className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none placeholder:text-slate-400 focus:border-cyan-500 focus:ring-2 focus:ring-cyan-100"
            />
          </div>
          {error && (
            <p className="rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-600">
              <Icon icon="solar:danger-triangle-outline" width={14} className="inline mr-1" />
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={loading || !username.trim() || !password}
            className="w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {loading ? '登录中…' : '登录'}
          </button>
        </form>
        <p className="mt-5 text-center text-xs text-slate-400">HR 与面试官使用各自账号登录，权限与数据范围不同。</p>
      </div>
    </div>
  )
}
