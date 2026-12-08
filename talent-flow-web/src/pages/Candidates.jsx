import { useEffect, useMemo, useRef, useState } from 'react'
import Icon from '../components/Icon'
import Modal, { ModalHeader } from '../components/Modal'
import { useApp } from '../context/AppContext'
import { upsertCandidateMatch, ALGO_SETTINGS } from '../utils/matchScore'
import { API_BASE, apiFetch } from '../utils/api'
import { JobfitTable, AiAnalysisBlock } from '../components/CandidateBlocks'

const PAGE_SIZE = 10 // 候选人列表每页条数

// 拉取全部职位（id → name 映射，用于意向职位展示与筛选）
async function fetchJobs() {
  const res = await apiFetch(`${API_BASE}/jobs`)
  const json = await res.json()
  if (!res.ok || json.code !== 0) throw new Error(json.message || '职位查询失败')
  return json.data || []
}

// 拉取 review / finish 状态候选人（已解析未确认 + 已确认）
async function fetchCandidates() {
  const res = await apiFetch(`${API_BASE}/candidates?status=all&page_size=500`)
  const json = await res.json()
  if (!res.ok || json.code !== 0) throw new Error(json.message || '候选人查询失败')
  return (json.data?.items || []).filter((c) => c.status === 'review' || c.status === 'finish')
}

// 拉取某候选人的职位匹配建议（jobfits），按所属职位要求项补齐名称
async function fetchJobfits(candidate, jobIdMap) {
  const [fitRes, reqRes] = await Promise.all([
    apiFetch(`${API_BASE}/jobfits/candidates/${candidate.id}`),
    candidate.job_id
      ? apiFetch(`${API_BASE}/requirements/${candidate.job_id}/items`)
      : Promise.resolve(null),
  ])
  const fitJson = await fitRes.json()
  const reqJson = reqRes ? await reqRes.json() : null
  const reqMap = new Map((reqJson?.data || []).map((r) => [r.id, r.name]))
  return (fitJson.data || []).map((f) => ({ ...f, name: reqMap.get(f.requirement_item_id) || '未知要求项' }))
}

// 拉取某候选人的岗位匹配打分（matches）
async function fetchMatches(candidateId) {
  const res = await apiFetch(`${API_BASE}/matches/candidates/${candidateId}`)
  const json = await res.json()
  if (!res.ok || json.code !== 0) throw new Error(json.message || '打分查询失败')
  return json.data || []
}

export default function Candidates() {
  const { navigate, showToast, setImportQueue, user } = useApp()
  // 面试官只读：仅查看本部门候选人，无编辑/删除/采纳操作
  const readOnly = user?.role === 'interviewer'
  const [candidates, setCandidates] = useState([])
  const [jobs, setJobs] = useState([])
  const [scores, setScores] = useState({}) // candidate_id → score
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')
  const [dept, setDept] = useState('all')
  const [job, setJob] = useState('all')
  const [detail, setDetail] = useState(null) // { candidate, fits }
  const [detailLoading, setDetailLoading] = useState(false)
  const [resumeLoading, setResumeLoading] = useState(false)

  // 查看简历原文件：走鉴权接口取 blob 再打开，避免在 URL 上暴露路径（面试官仅本部门）
  const viewResume = async (c) => {
    if (resumeLoading) return
    setResumeLoading(true)
    try {
      const res = await apiFetch(`${API_BASE}/resumes/${c.id}/file`)
      if (!res.ok) throw new Error('简历文件不存在或无权查看')
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      window.open(url, '_blank')
      setTimeout(() => URL.revokeObjectURL(url), 60_000)
    } catch (e) {
      showToast(`查看简历失败：${e.message}`, 'error')
    } finally {
      setResumeLoading(false)
    }
  }
  const [editForm, setEditForm] = useState(null)
  const [reviewNote, setReviewNote] = useState('') // HR 复核意见
  const [dirty, setDirty] = useState(false) // 有未保存修改
  const [page, setPage] = useState(1) // 当前页码

  const load = async () => {
    setLoading(true)
    try {
      const [jobList, list] = await Promise.all([fetchJobs(), fetchCandidates()])
      setJobs(jobList)
      setCandidates(list)
      // 拉取每个候选人的匹配打分，取其关联职位的打分（无则空）
      const scoreMap = {}
      await Promise.all(
        list.map(async (c) => {
          try {
            const matches = await fetchMatches(c.id)
            const hit = matches.find((m) => m.job_id === c.job_id)
            if (hit) scoreMap[c.id] = hit.score
          } catch { /* 单个失败忽略 */ }
        })
      )
      setScores(scoreMap)
    } catch (e) {
      showToast(`加载失败：${e.message}`, 'error')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [])

  const jobIdMap = useMemo(
    () => new Map(jobs.map((j) => [j.id, j.dept_label ? `${j.dept_label}-${j.name}` : j.name])),
    [jobs]
  )

  // 职位 → 部门名映射，用于按部门筛选
  const jobDeptMap = useMemo(() => new Map(jobs.map((j) => [j.id, j.dept_label || ''])), [jobs])
  // 部门选项：从职位列表去重
  const deptOptions = useMemo(
    () => [...new Set(jobs.map((j) => j.dept_label).filter(Boolean))],
    [jobs]
  )
  // 职位选项：部门筛选后联动，仅显示职位名
  const jobOptions = useMemo(
    () => (dept === 'all' ? jobs : jobs.filter((j) => j.dept_label === dept)),
    [jobs, dept]
  )

  // 切换部门时，若当前选中职位不属于该部门则重置
  const onDeptChange = (v) => {
    setDept(v)
    if (job !== 'all') {
      const sel = jobs.find((j) => String(j.id) === job)
      if (!sel || (v !== 'all' && sel.dept_label !== v)) setJob('all')
    }
  }

  const filtered = useMemo(() => {
    const kw = search.trim().toLowerCase()
    return candidates.filter((c) => {
      const jobName = jobIdMap.get(c.job_id) || ''
      const haystack = `${c.name || ''} ${c.phone || ''} ${c.email || ''} ${jobName}`.toLowerCase()
      return (
        (!kw || haystack.includes(kw)) &&
        (dept === 'all' || jobDeptMap.get(c.job_id) === dept) &&
        (job === 'all' || String(c.job_id) === job)
      )
    })
  }, [candidates, jobIdMap, jobDeptMap, search, dept, job])

  // 分页
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const safePage = Math.min(page, totalPages)
  const paginated = useMemo(
    () => filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [filtered, safePage]
  )

  // 筛选条件变化时回到第一页
  useEffect(() => {
    setPage(1)
  }, [search, dept, job])

  // 统计卡：基于真实数据计算
  const stats = useMemo(() => {
    const total = candidates.length
    const confirmed = candidates.filter((c) => c.status === 'finish').length
    const weekAgo = Date.now() - 7 * 24 * 3600 * 1000
    const weekNew = candidates.filter((c) => new Date(c.created_at).getTime() >= weekAgo).length
    return [
      { label: '候选人总数', value: total, note: `本周新增 ${weekNew} 人`, noteClass: 'text-emerald-600', icon: 'solar:users-group-rounded-outline', iconClass: 'text-cyan-600' },
      { label: '已确认', value: confirmed, note: '导入流程中已完成确认', noteClass: 'text-emerald-600', icon: 'solar:check-circle-outline', iconClass: 'text-emerald-500' },
      { label: '待确认', value: total - confirmed, note: '已解析待人工确认', icon: 'solar:hourglass-line-outline', iconClass: 'text-amber-500' },
      { label: '本周新增', value: weekNew, note: '近 7 天导入的候选人', icon: 'solar:calendar-mark-outline', iconClass: 'text-violet-600' },
    ]
  }, [candidates])

  const resetFilters = () => {
    setSearch('')
    setDept('all')
    setJob('all')
  }

  // 打开详情弹窗（可查看可编辑），并加载匹配建议
  const fitsOriginalRef = useRef({}) // 打开时的匹配建议快照，供采纳事件计算 fit_diff
  const openDetail = async (c) => {
    setDetail({ candidate: c, fits: [] })
    setEditForm({
      name: c.name || '',
      job_id: c.job_id ?? '',
      phone: c.phone || '',
      email: c.email || '',
      experience: c.experience || '',
    })
    setReviewNote(c.review_note || '')
    setDirty(false)
    setDetailLoading(true)
    try {
      const fits = await fetchJobfits(c, jobIdMap)
      fitsOriginalRef.current = Object.fromEntries(fits.map((f) => [f.id, { name: f.name, suggestion: f.suggestion }]))
      setDetail({ candidate: c, fits })
    } catch {
      setDetail({ candidate: c, fits: [] })
    } finally {
      setDetailLoading(false)
    }
  }

  // 修改某条匹配建议，标记为已修改（依据为 AI 解析结果，不允许编辑）
  const setFitField = (fitId, k, v) => {
    setDetail((d) => (d ? { ...d, fits: d.fits.map((f) => (f.id === fitId ? { ...f, [k]: v, _dirty: true } : f)) } : d))
    setDirty(true)
  }

  // 保存所有被修改过的匹配建议
  const saveFits = async () => {
    if (!detail) return
    const changed = detail.fits.filter((f) => f._dirty)
    if (changed.length === 0) return
    await Promise.all(
      changed.map(async (f) => {
        const res = await apiFetch(`${API_BASE}/jobfits/${f.id}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ suggestion: f.suggestion, evidence: f.evidence || '' }),
        })
        const json = await res.json()
        if (!res.ok || json.code !== 0) throw new Error(json.message || '匹配建议保存失败')
      })
    )
    setDetail((d) => (d ? { ...d, fits: d.fits.map(({ _dirty, ...rest }) => rest) } : d))
  }

  const setField = (k, v) => {
    setEditForm((f) => ({ ...f, [k]: v }))
    setDirty(true)
  }

  // 静默关闭弹框（X 按钮/遮罩点击）：丢弃未保存改动，候选人状态不变（等同暂不处理，不弹 toast）
  const discardDetail = () => {
    setDirty(false)
    setDetail(null)
  }

  // 基础信息校验：与导入预览区一致，四项必填均非空
  const editValid = !!(
    editForm &&
    editForm.name.trim() &&
    editForm.phone.trim() &&
    editForm.email.trim() &&
    editForm.experience.trim()
  )

  // 三个按钮的统一出口（与导入预览区一致）：
  // reject=暂不处理(仅关闭,候选人保持 review 待确认)、edit_adopt=先保存基础信息/复核意见/匹配建议再确认、adopt=不保存改动直接确认
  const handleAdopt = async (mode) => {
    const c = detail?.candidate
    if (!c) return
    // 暂不处理：候选人保持 review 状态，仅上报事件并关闭弹框
    if (mode === 'reject') {
      apiFetch(`${API_BASE}/candidates/${c.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'reject', has_review_note: !!reviewNote.trim() }),
      }).catch(() => {}) // 事件上报失败不影响交互
      setDirty(false)
      setDetail(null)
      showToast(`已暂不处理「${editForm.name.trim() || c.name || '未命名'}」，该候选人仍为待确认状态`)
      return
    }
    if (!editValid) { showToast('请补全候选人基础信息后再采纳'); return }
    // 采纳：有未保存修改时提示将不保存（匹配建议的本地改动也会被丢弃），但已填写的复核意见会保留
    if (mode === 'adopt' && dirty) {
      if (!window.confirm('基础信息与匹配建议的改动不会被保存，但已填写的 HR 复核意见会一并保存。确定继续采纳吗？')) return
    }
    // 匹配建议改动（仅修改后采纳时随确认事件上报）：在 saveFits 清除 _dirty 前计算
    const fitChanges = (detail.fits || [])
      .filter((f) => f._dirty)
      .map((f) => {
        const orig = fitsOriginalRef.current[f.id] || {}
        return { fit_id: f.id, item_name: orig.name ?? f.name ?? null, before: orig.suggestion ?? null, after: f.suggestion }
      })
    try {
      if (mode === 'edit_adopt') {
        // 先保存基础信息 + 复核意见
        const res = await apiFetch(`${API_BASE}/candidates/${c.id}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: editForm.name.trim(),
            job_id: editForm.job_id ? Number(editForm.job_id) : null,
            phone: editForm.phone.trim(),
            email: editForm.email.trim(),
            experience: editForm.experience.trim(),
            review_note: reviewNote.trim(),
          }),
        })
        const json = await res.json()
        if (!res.ok || json.code !== 0) throw new Error(json.message || '保存失败')
        // 匹配建议的本地改动随「修改后采纳」一并提交
        await saveFits()
      }
      // 确认前先计算/更新匹配分：基础信息与匹配建议已落库，得分随本次确认写入 matches，
      // 后端确认事件日志因此能记录到本次得分（算分失败不阻塞确认）
      const confirmJobId = Number(editForm.job_id) || c.job_id
      if (confirmJobId) {
        try {
          const saved = await upsertCandidateMatch(c.id, confirmJobId)
          setScores((s) => ({ ...s, [c.id]: saved.score }))
        } catch { /* 打分失败不影响确认流程 */ }
      }
      // 确认：状态置为 finish；「采纳」模式下复核意见随本次请求一并提交（单次 PUT，避免两次请求间的覆盖）
      // action / has_review_note / fit_changes 仅用于后端结构化日志，不落业务库
      const res = await apiFetch(`${API_BASE}/candidates/${c.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          status: 'finish',
          ...(mode === 'adopt' ? { review_note: reviewNote.trim() || null } : {}),
          action: mode,
          has_review_note: !!reviewNote.trim(),
          ...(mode === 'edit_adopt' ? { fit_changes: fitChanges } : {}),
        }),
      })
      const json = await res.json()
      if (!res.ok || json.code !== 0) throw new Error(json.message || '确认失败')
      const fin = json.data
      // 同步本地列表与导入队列
      setCandidates((list) => list.map((it) => (it.id === c.id ? { ...it, ...fin } : it)))
      setImportQueue((q) => q.filter((it) => it.candidate_id !== c.id))
      setDirty(false)
      setDetail(null)
      const label = mode === 'adopt' ? '已采纳' : '已修改并采纳'
      showToast(`${label}「${fin.name || editForm.name.trim() || '未命名'}」`)
    } catch (e) {
      showToast(`操作失败：${e.message}`, 'error')
    }
  }

  const deleteCandidate = async (c) => {
    if (!window.confirm(`确定要删除候选人「${c.name || '未命名'}」吗？此操作不可恢复。`)) return
    try {
      const res = await apiFetch(`${API_BASE}/candidates/${c.id}`, { method: 'DELETE' })
      const json = await res.json()
      if (!res.ok || json.code !== 0) throw new Error(json.message || '删除失败')
      setCandidates((list) => list.filter((x) => x.id !== c.id))
      showToast(`候选人「${c.name || '未命名'}」已删除`)
    } catch (e) {
      showToast(`删除失败：${e.message}`, 'error')
    }
  }

  return (
    <section className="p-4 md:p-8 max-w-[1440px] mx-auto">
      <div className="flex items-start justify-between mb-7">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl md:text-2xl font-bold text-slate-900">候选人管理</h1>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-700">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>实时更新
            </span>
          </div>
          <p className="mt-2 text-sm text-slate-500">显示已解析的候选人，含待确认与已确认</p>
        </div>
        {!readOnly && (
          <button
            onClick={() => navigate('import')}
            className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-slate-800"
          >
            <Icon icon="solar:upload-outline" width={18} />导入简历
          </button>
        )}
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 md:gap-5 mb-6">
        {stats.map((s) => (
          <div key={s.label} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between text-sm text-slate-500">
              <span>{s.label}</span>
              <Icon icon={s.icon} width={20} className={s.iconClass} />
            </div>
            <div className="mt-3 text-3xl font-bold text-slate-900">{s.value}</div>
            <p className={`mt-2 text-xs ${s.noteClass || 'text-slate-500'}`}>{s.note}</p>
          </div>
        ))}
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="border-b border-slate-200 p-4 md:p-5">
          <div className="flex flex-wrap gap-3">
            <label className="relative min-w-0 md:min-w-[300px] w-full md:w-auto flex-1">
              <Icon icon="solar:magnifer-outline" width={18} className="absolute left-3 top-3 text-slate-400" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜索姓名、职位或联系方式"
                className="w-full rounded-lg border border-slate-300 py-2.5 pl-10 pr-3 text-sm outline-none focus:border-cyan-500 focus:ring-2 focus:ring-cyan-100"
              />
            </label>
            <select value={dept} onChange={(e) => onDeptChange(e.target.value)} className="rounded-lg border border-slate-300 px-3 py-2.5 text-sm">
              <option value="all">全部意向部门</option>
              {deptOptions.map((d) => (
                <option key={d} value={d}>{d}</option>
              ))}
            </select>
            <select value={job} onChange={(e) => setJob(e.target.value)} className="rounded-lg border border-slate-300 px-3 py-2.5 text-sm">
              <option value="all">全部意向职位</option>
              {jobOptions.map((j) => (
                <option key={j.id} value={j.id}>{j.name}</option>
              ))}
            </select>
            <button onClick={resetFilters} className="inline-flex items-center gap-1 rounded-lg px-3 py-2.5 text-sm text-slate-500 hover:bg-slate-100">
              <Icon icon="solar:restart-outline" width={17} />重置
            </button>
          </div>
        </div>

        {/* 桌面端表格；移动端隐藏，改用下方卡片列表 */}
        <div className="hidden md:block overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500">
              <tr>
                <th className="px-6 py-3 text-left font-semibold">候选人</th>
                <th className="px-3 py-3 text-left font-semibold">联系电话</th>
                <th className="px-3 py-3 text-left font-semibold">邮箱地址</th>
                <th className="px-3 py-3 text-left font-semibold">意向职位</th>
                <th className="px-3 py-3 text-left font-semibold">状态</th>
                <th className="px-3 py-3 text-left font-semibold">AI 匹配度</th>
                <th className="px-6 py-3 text-right font-semibold">操作</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={7} className="px-6 py-12 text-center text-sm text-slate-400">加载中…</td>
                </tr>
              ) : paginated.map((c) => (
                <tr key={c.id} className="border-t border-slate-100 hover:bg-slate-50">
                  <td className="px-6 py-4">
                    <div className="flex items-center gap-3">
                      <div className="flex h-10 w-10 items-center justify-center rounded-full bg-gradient-to-br from-cyan-500 to-blue-600 font-bold text-white">
                        {(c.name || '?').slice(0, 1)}
                      </div>
                      <div>
                        <div className="font-semibold text-slate-800">{c.name || '未命名'}</div>
                        <div className="mt-1 text-xs text-slate-500">导入于 {new Date(c.created_at).toLocaleDateString()}</div>
                      </div>
                    </div>
                  </td>
                  <td className="px-3 py-4 text-slate-600">{c.phone || '—'}</td>
                  <td className="px-3 py-4 text-slate-600">{c.email || '—'}</td>
                  <td className="px-3 py-4 text-slate-600">{c.job_id ? (jobIdMap.get(c.job_id) || '—') : '—'}</td>
                  <td className="px-3 py-4">
                    <div className="flex items-center gap-1.5">
                      <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${
                        c.status === 'finish' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'
                      }`}>
                        {c.status === 'finish' ? '已确认' : '待确认'}
                      </span>
                      {c.status === 'finish' && scores[c.id] >= ALGO_SETTINGS.recommendThreshold && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-cyan-50 px-2.5 py-1 text-xs font-medium text-cyan-700">
                          <Icon icon="solar:stars-outline" width={13} />推荐
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-4">
                    {scores[c.id] != null ? (
                      <div className="flex items-center gap-2">
                        <span className={`font-bold ${
                          scores[c.id] >= 75 ? 'text-emerald-600' : scores[c.id] >= 50 ? 'text-amber-600' : 'text-rose-600'
                        }`}>{scores[c.id]} 分</span>
                        <div className="h-1.5 w-16 rounded-full bg-slate-100">
                          <div
                            className={`h-full rounded-full ${
                              scores[c.id] >= 75 ? 'bg-emerald-500' : scores[c.id] >= 50 ? 'bg-amber-500' : 'bg-rose-500'
                            }`}
                            style={{ width: `${scores[c.id]}%` }}
                          ></div>
                        </div>
                      </div>
                    ) : (
                      <span className="text-slate-300">—</span>
                    )}
                  </td>
                  <td className="px-6 py-4 text-right">
                    <div className="flex justify-end gap-2">
                      {readOnly ? (
                        <button onClick={() => openDetail(c)} className="font-medium text-slate-600 hover:text-slate-900">查看</button>
                      ) : c.status === 'review' ? (
                        <button onClick={() => openDetail(c)} className="font-medium text-emerald-600 hover:text-emerald-900">确认</button>
                      ) : (
                        <button onClick={() => openDetail(c)} className="font-medium text-cyan-700 hover:text-cyan-900">编辑</button>
                      )}
                      {!readOnly && <button onClick={() => deleteCandidate(c)} className="text-rose-500 hover:text-rose-700">删除</button>}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* 移动端卡片列表；桌面端隐藏 */}
        <div className="md:hidden divide-y divide-slate-100">
          {loading ? (
            <div className="px-6 py-12 text-center text-sm text-slate-400">加载中…</div>
          ) : paginated.map((c) => (
            <div key={c.id} className="p-4">
              <div className="flex items-start gap-3">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-cyan-500 to-blue-600 font-bold text-white">
                  {(c.name || '?').slice(0, 1)}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <div className="font-semibold text-slate-800 truncate">{c.name || '未命名'}</div>
                    <span className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-medium ${
                      c.status === 'finish' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'
                    }`}>
                      {c.status === 'finish' ? '已确认' : '待确认'}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    {c.job_id ? (jobIdMap.get(c.job_id) || '—') : '—'} · {c.phone || '—'}
                  </div>
                  <div className="mt-1 truncate text-xs text-slate-400">{c.email || '—'}</div>
                  <div className="mt-3 flex items-center justify-between">
                    <div>
                      {scores[c.id] != null ? (
                        <div className="flex items-center gap-2">
                          <span className={`text-sm font-bold ${
                            scores[c.id] >= 75 ? 'text-emerald-600' : scores[c.id] >= 50 ? 'text-amber-600' : 'text-rose-600'
                          }`}>{scores[c.id]} 分</span>
                          <div className="h-1.5 w-16 rounded-full bg-slate-100">
                            <div
                              className={`h-full rounded-full ${
                                scores[c.id] >= 75 ? 'bg-emerald-500' : scores[c.id] >= 50 ? 'bg-amber-500' : 'bg-rose-500'
                              }`}
                              style={{ width: `${scores[c.id]}%` }}
                            ></div>
                          </div>
                        </div>
                      ) : (
                        <span className="text-sm text-slate-300">—</span>
                      )}
                    </div>
                    <div className="flex gap-4 text-sm">
                      {readOnly ? (
                        <button onClick={() => openDetail(c)} className="font-medium text-slate-600">查看</button>
                      ) : c.status === 'review' ? (
                        <button onClick={() => openDetail(c)} className="font-medium text-emerald-600">确认</button>
                      ) : (
                        <button onClick={() => openDetail(c)} className="font-medium text-cyan-700">编辑</button>
                      )}
                      {!readOnly && <button onClick={() => deleteCandidate(c)} className="font-medium text-rose-500">删除</button>}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>

        {!loading && filtered.length === 0 && (
          <div className="px-6 py-12 text-center">
            <Icon icon="solar:magnifer-outline" width={34} className="text-slate-300" />
            <p className="mt-3 font-medium text-slate-600">暂无已确认的候选人</p>
            <p className="mt-1 text-sm text-slate-400">在导入简历页完成解析并确认后，候选人将在此显示。</p>
          </div>
        )}

        {/* 分页栏 */}
        {!loading && filtered.length > 0 && (
          <div className="flex items-center justify-between border-t border-slate-200 px-6 py-4">
            <span className="text-xs text-slate-500">
              共 {filtered.length} 条 · 第 {safePage} / {totalPages} 页
            </span>
            <div className="flex items-center gap-1">
              <button
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={safePage <= 1}
                className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <Icon icon="solar:alt-arrow-left-outline" width={16} />上一页
              </button>
              {Array.from({ length: totalPages }, (_, i) => i + 1).map((p) => (
                <button
                  key={p}
                  onClick={() => setPage(p)}
                  className={`h-8 w-8 rounded-lg text-sm font-medium ${
                    p === safePage ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  {p}
                </button>
              ))}
              <button
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={safePage >= totalPages}
                className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                下一页<Icon icon="solar:alt-arrow-right-outline" width={16} />
              </button>
            </div>
          </div>
        )}
      </div>

      {/* 候选人详情/编辑弹窗（查看与修改合一；面试官为只读查看） */}
      <Modal open={!!detail} onClose={discardDetail} maxWidth="max-w-2xl">
        {detail && editForm && (
          <>
            <ModalHeader
              title={`${detail.candidate.name || '未命名'} · 候选人详情`}
              subtitle={readOnly ? '只读查看，如需修改请联系 HR。' : '查看解析信息，可修改后采纳或直接采纳。'}
              onClose={discardDetail}
            />
            <div className="flex-1 p-4 md:p-6 overflow-y-auto">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 md:gap-5">
                <label className="text-sm font-medium text-slate-700">
                  候选人姓名
                  <input value={editForm.name} onChange={(e) => setField('name', e.target.value)} disabled={readOnly} className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-cyan-500 disabled:bg-slate-50 disabled:text-slate-500" />
                </label>
                <label className="text-sm font-medium text-slate-700">
                  意向职位
                  <select value={editForm.job_id} onChange={(e) => setField('job_id', e.target.value)} disabled={readOnly} className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-cyan-500 disabled:bg-slate-50 disabled:text-slate-500">
                    <option value="">未指定</option>
                    {jobs.map((j) => (
                      <option key={j.id} value={j.id}>{j.dept_label ? `${j.dept_label}-${j.name}` : j.name}</option>
                    ))}
                  </select>
                </label>
                <label className="text-sm font-medium text-slate-700">
                  联系电话
                  <input value={editForm.phone} onChange={(e) => setField('phone', e.target.value)} disabled={readOnly} className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-cyan-500 disabled:bg-slate-50 disabled:text-slate-500" />
                </label>
                <label className="text-sm font-medium text-slate-700">
                  邮箱地址
                  <input value={editForm.email} onChange={(e) => setField('email', e.target.value)} disabled={readOnly} className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-cyan-500 disabled:bg-slate-50 disabled:text-slate-500" />
                </label>
                <label className="text-sm font-medium text-slate-700">
                  工作年限
                  <input value={editForm.experience} onChange={(e) => setField('experience', e.target.value)} placeholder="如 5 年" disabled={readOnly} className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm outline-none focus:border-cyan-500 disabled:bg-slate-50 disabled:text-slate-500" />
                </label>
              </div>

              <div className="mt-5">
                <JobfitTable
                  fits={detail.fits}
                  onChangeSuggestion={readOnly ? undefined : (fitId, v) => setFitField(fitId, 'suggestion', v)}
                  loading={detailLoading}
                  dense
                />
              </div>

              <div className="mt-5">
                <AiAnalysisBlock candidate={detail.candidate} />
              </div>

              {/* HR 复核意见 */}
              <div className="mt-5">
                <label className="block text-sm font-medium text-slate-700">
                  HR 复核意见
                  <textarea
                    value={reviewNote}
                    onChange={(e) => { setReviewNote(e.target.value); setDirty(true) }}
                    rows={2}
                    disabled={readOnly}
                    placeholder="可填写面试安排、跟进要点、薪资预期等备注…"
                    className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-cyan-500 resize-none disabled:bg-slate-50 disabled:text-slate-500"
                  />
                </label>
              </div>
            </div>
            <div className="flex items-center justify-end gap-3 rounded-b-2xl bg-slate-50 px-6 py-4">
              <button
                onClick={() => viewResume(detail.candidate)}
                disabled={resumeLoading}
                className={`mr-auto inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-medium text-slate-600 hover:bg-slate-100 ${resumeLoading ? 'opacity-50 cursor-wait' : ''}`}
              >
                <Icon icon="solar:document-text-outline" width={18} />
                {resumeLoading ? '加载中…' : '查看简历'}
              </button>
              {readOnly ? (
                <button
                  onClick={discardDetail}
                  className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-medium text-slate-600 hover:bg-slate-100"
                >
                  <Icon icon="solar:close-circle-outline" width={18} />
                  关闭
                </button>
              ) : (
                <>
                  {!editValid && (
                    <span className="mr-auto text-xs text-amber-600">基础信息存在空白，补全后方可采纳</span>
                  )}
                  <button
                    onClick={() => handleAdopt('reject')}
                    className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2.5 text-sm font-medium text-slate-600 hover:bg-slate-100"
                  >
                    <Icon icon="solar:clock-circle-outline" width={18} />
                    暂不处理
                  </button>
                  <button
                    onClick={() => handleAdopt('edit_adopt')}
                    disabled={!dirty || !editValid}
                    className={`inline-flex items-center gap-2 rounded-lg border border-cyan-200 bg-white px-4 py-2.5 text-sm font-medium text-cyan-700 hover:bg-cyan-50 ${!dirty || !editValid ? 'opacity-50 cursor-not-allowed' : ''}`}
                  >
                    <Icon icon="solar:pen-outline" width={18} />
                    修改后采纳
                  </button>
                  <button
                    onClick={() => handleAdopt('adopt')}
                    disabled={!editValid}
                    className={`inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-slate-800 ${!editValid ? 'opacity-50 cursor-not-allowed' : ''}`}
                  >
                    <Icon icon="solar:check-circle-outline" width={18} />
                    采纳
                  </button>
                </>
              )}
            </div>
          </>
        )}
      </Modal>
    </section>
  )
}
