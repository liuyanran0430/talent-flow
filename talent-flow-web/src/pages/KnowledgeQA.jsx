import { useEffect, useRef, useState } from 'react'
import Icon from '../components/Icon'
import Modal, { ModalHeader } from '../components/Modal'
import { useApp } from '../context/AppContext'
import { API_BASE, apiFetch } from '../utils/api'
import { clearActiveRequestId, setActiveRequestId } from '../utils/requestContext'

/**
 * 招聘知识问答页（对话区 + 右侧会话历史）
 *
 * 会话与追问上下文持久化在后端（qa_sessions / qa_messages）：
 * 首问成功后自动保存，可从右侧历史面板切换、搜索、重命名与删除。
 * 问题分类、检索、生成与校验全部由后端完成。
 */

const QUICK_QUESTIONS = [
  '大模型应用工程师岗位的必须项有哪些？',
  '面试评价等级怎么划分？',
  '候选人四种状态分别是什么意思？',
  '简历解析失败了怎么办？',
]

function newSessionId() {
  return typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID().replace(/-/g, '').slice(0, 16)
    : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`
}

function fmtSessionTime(value) {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return ''
  const hhmm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  const date = `${d.getMonth() + 1}/${d.getDate()}`
  return d.getFullYear() === new Date().getFullYear() ? `${date} ${hhmm}` : `${d.getFullYear()}/${date} ${hhmm}`
}

// 拉取会话历史列表（keyword 按标题过滤）
async function fetchSessionList(keyword) {
  const params = keyword ? `?keyword=${encodeURIComponent(keyword)}` : ''
  const res = await apiFetch(`${API_BASE}/qa/sessions${params}`)
  const json = await res.json()
  if (!res.ok || json.code !== 0) throw new Error(json.message || '会话列表查询失败')
  return json.data || []
}

// 拉取会话详情（含消息，assistant 消息带完整结果字段）
async function fetchSessionDetail(sessionId) {
  const res = await apiFetch(`${API_BASE}/qa/sessions/${sessionId}`)
  const json = await res.json()
  if (!res.ok || json.code !== 0) throw new Error(json.message || '会话详情查询失败')
  return json.data
}

async function renameSessionApi(sessionId, title) {
  const res = await apiFetch(`${API_BASE}/qa/sessions/${sessionId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  })
  const json = await res.json()
  if (!res.ok || json.code !== 0) throw new Error(json.message || '重命名失败')
  return json.data
}

async function deleteSessionApi(sessionId) {
  const res = await apiFetch(`${API_BASE}/qa/sessions/${sessionId}`, { method: 'DELETE' })
  const json = await res.json()
  if (!res.ok || json.code !== 0) throw new Error(json.message || '删除失败')
}

function candidateLabel(candidate) {
  return [candidate.department_name, candidate.job_name].filter(Boolean).join(' / ')
}

function FixedBubble({ message }) {
  const options = message.pendingIntent?.candidates || []
  return (
    <div className="space-y-3">
      <p className="text-sm leading-6 text-slate-700">{message.answer?.answer}</p>
      {options.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {options.map((c) => (
            <button
              key={`${c.job_id}-${candidateLabel(c)}`}
              onClick={() => message.onPickOption?.(candidateLabel(c))}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:border-cyan-200 hover:bg-cyan-50"
            >
              {candidateLabel(c)}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function AnswerCard({ message, onCitationClick }) {
  const answer = message.answer || {}
  const citations = answer.citations || []
  return (
    <div className="space-y-3">
      {message.job && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
          <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-600">
            {message.job.department_name}
          </span>
          <span className="font-medium text-slate-800">{message.job.job_name}</span>
          <span className="text-slate-400">职位要求 {message.job.requirements?.length || 0} 条</span>
        </div>
      )}
      <div>
        <div className="mb-1.5 text-xs font-semibold text-cyan-700">结论</div>
        <p className="whitespace-pre-wrap text-sm leading-6 text-slate-700">{answer.answer}</p>
      </div>
      {citations.length > 0 && (
        <div>
          <div className="mb-1.5 text-xs font-semibold text-cyan-700">依据</div>
          <div className="flex flex-wrap gap-2">
            {citations.map((c) => (
              <button
                key={c.source_id}
                onClick={() => onCitationClick(c)}
                title={`${c.document_name} · ${c.segment_id}`}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:border-cyan-200 hover:bg-cyan-50"
              >
                <Icon icon="solar:book-2-outline" width={14} className="text-slate-400" />
                <span className="font-medium text-slate-800">{c.source_id}</span>
                <span className="text-slate-400">·</span>
                <span>{c.document_name}</span>
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                  {c.segment_id}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
      {answer.notice && (
        <div className="rounded-lg bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-700">
          <Icon icon="solar:lightbulb-outline" width={14} className="inline mr-1" />
          {answer.notice}
        </div>
      )}
      {!answer.grounded && (
        <div className="rounded-lg bg-rose-50 px-3 py-2 text-xs leading-5 text-rose-600">
          <Icon icon="solar:danger-triangle-outline" width={14} className="inline mr-1" />
          回答可能含非制度内容，请以引用依据为准
        </div>
      )}
    </div>
  )
}

export default function KnowledgeQA() {
  const { showToast, navigate, selectedJob } = useApp()
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [thinking, setThinking] = useState(false)
  const [pendingIntent, setPendingIntent] = useState(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [sessionId, setSessionId] = useState(newSessionId())
  // 右侧会话历史面板
  const [sessions, setSessions] = useState([])
  const [sessionsLoading, setSessionsLoading] = useState(false)
  const [sessionKeyword, setSessionKeyword] = useState('')
  const [renameTarget, setRenameTarget] = useState(null)
  const [renameValue, setRenameValue] = useState('')
  const [deleteTargetId, setDeleteTargetId] = useState(null)
  const listRef = useRef(null)
  const requestIdRef = useRef(null)

  // 会话列表刷新：挂载时与搜索关键词变化时调用，提问成功后也会触发
  const refreshSessions = async (keyword = sessionKeyword) => {
    setSessionsLoading(true)
    try {
      setSessions(await fetchSessionList(keyword))
    } catch {
      // 列表加载失败不打断对话，仅清空
      setSessions([])
    } finally {
      setSessionsLoading(false)
    }
  }

  useEffect(() => {
    refreshSessions()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionKeyword])

  // 新消息或思考态变化时滚动到底部
  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight
  }, [messages, thinking])

  const buildHistory = () => {
    const items = []
    for (const message of messages) {
      if (message.role === 'user') {
        items.push({ question: message.text, answer: '' })
      } else if (message.role === 'assistant' && items.length) {
        items[items.length - 1].answer = message.answer?.answer || ''
      }
    }
    return items.slice(-8) // 与后端 QA_MAX_HISTORY_TURNS 对齐，超出的由后端截断/摘要
  }

  // 发送提问：SSE 流式接收回答（meta → delta* → final），delta 渐进渲染，final 为权威内容覆盖
  const ask = async (text) => {
    const question = (text ?? input).trim()
    if (!question || thinking) return
    const userMessage = { id: `u-${Date.now()}`, role: 'user', text: question }
    setMessages((prev) => [...prev, userMessage])
    setInput('')
    setThinking(true)
    const streamId = `a-${Date.now() + 1}`
    let firstDelta = true
    const appendDelta = (delta) => {
      if (firstDelta) {
        firstDelta = false
        setThinking(false) // 收到首个增量后关闭“检索中”提示
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.id === streamId ? { ...m, answer: { ...m.answer, answer: (m.answer?.answer || '') + delta } } : m,
        ),
      )
    }
    // 流式读取超时保护：回答长时间无数据时中断并提示
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 180_000)
    try {
      const res = await apiFetch(`${API_BASE}/qa/ask/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          question,
          session_id: sessionId,
          history: buildHistory(),
          pending_intent: pendingIntent,
        }),
        signal: controller.signal,
      })
      if (!res.ok) {
        let msg = `请求失败（${res.status}）`
        try {
          const j = await res.json()
          msg = j.detail || j.message || msg
        } catch { /* 非 JSON 响应体，使用默认文案 */ }
        throw new Error(msg)
      }
      // 流式占位气泡：delta 到达前显示为空，由“检索中”提示覆盖
      setMessages((prev) => [
        ...prev,
        {
          id: streamId,
          role: 'assistant',
          answer: { answer: '', answerable: true, citations: [], grounded: true },
        },
      ])

      const reader = res.body.getReader()
      const decoder = new TextDecoder('utf-8')
      let buf = ''
      let finalData = null
      let errorMsg = null
      const handleBlock = (block) => {
        let event = 'message'
        const dataLines = []
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) event = line.slice(6).trim()
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
        }
        if (!dataLines.length) return
        let data
        try {
          data = JSON.parse(dataLines.join('\n'))
        } catch {
          return
        }
        if (event === 'meta') {
          requestIdRef.current = data.request_id
          setActiveRequestId(data.request_id)
        } else if (event === 'delta') {
          appendDelta(data.text || '')
        } else if (event === 'final') {
          finalData = data
        } else if (event === 'error') {
          errorMsg = data.message || '问答服务异常'
        }
      }
      // SSE 帧：event:/data: 行 + 空行分隔
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buf += decoder.decode(value, { stream: true })
        let idx
        while ((idx = buf.indexOf('\n\n')) >= 0) {
          handleBlock(buf.slice(0, idx))
          buf = buf.slice(idx + 2)
        }
      }
      if (errorMsg && !finalData) throw new Error(errorMsg)
      // final 覆盖流式内容：校验/重试可能修正已流出的文本，引用编号等以 final 为准
      const data = finalData || {}
      setMessages((prev) =>
        prev.map((m) =>
          m.id === streamId
            ? {
                id: streamId,
                role: 'assistant',
                category: data.category,
                hit: Boolean(data.hit),
                answer: data.answer || { answer: '', answerable: false, citations: [], grounded: true },
                job: data.job || null,
                pendingIntent: data.pending_intent || null,
              }
            : m,
        ),
      )
      setPendingIntent(data.pending_intent || null)
      refreshSessions()
    } catch (e) {
      const reason = e.name === 'AbortError' ? '回答超时，请重试' : e.message
      // 移除流式占位气泡，改为错误气泡
      setMessages((prev) => [
        ...prev.filter((m) => m.id !== streamId),
        {
          id: `e-${Date.now()}`,
          role: 'assistant',
          answer: {
            answer: `暂时无法完成本次请求：${reason}`,
            answerable: false,
            citations: [],
            grounded: true,
          },
          pendingIntent: null,
        },
      ])
      showToast(`问答失败：${reason}`, 'error')
    } finally {
      clearTimeout(timer)
      clearActiveRequestId(requestIdRef.current)
      requestIdRef.current = null
      setThinking(false)
    }
  }

  const pickOption = (option) => {
    setInput(option)
  }

  const handleCitationClick = (citation) => {
    // 岗位分支：跳转职位要求配置；制度分支：展示文档与片段信息
    if (citation.segment_id?.startsWith('REQ-') || citation.document_id?.startsWith('JOB-')) {
      const jobId = Number(String(citation.document_id).replace('JOB-', ''))
      if (jobId) {
        navigate('requirements', { id: jobId, name: citation.document_name })
        return
      }
    }
    showToast(`${citation.document_name} · ${citation.document_id} · ${citation.segment_id}`)
  }

  // 清空当前对话（不删除服务端历史），回到新建态
  const startNewSession = () => {
    if (requestIdRef.current) clearActiveRequestId(requestIdRef.current)
    requestIdRef.current = null
    setThinking(false)
    setMessages([])
    setInput('')
    setPendingIntent(null)
    setSessionId(newSessionId())
  }

  const resetSession = () => {
    setConfirmOpen(false)
    startNewSession()
    showToast('已开启新的对话')
  }

  // 打开历史会话：还原消息与追问上下文
  const openSession = async (targetId) => {
    if (thinking || targetId === sessionId) return
    try {
      const detail = await fetchSessionDetail(targetId)
      const restored = (detail.messages || []).map((m) =>
        m.role === 'user'
          ? { id: `u-${m.id}`, role: 'user', text: m.content }
          : {
              id: `a-${m.id}`,
              role: 'assistant',
              category: m.category,
              hit: Boolean(m.hit),
              answer: m.answer || {},
              job: m.job || null,
              pendingIntent: m.pending_intent || null,
            },
      )
      if (requestIdRef.current) clearActiveRequestId(requestIdRef.current)
      requestIdRef.current = null
      setThinking(false)
      setMessages(restored)
      const lastAssistant = [...restored].reverse().find((m) => m.role === 'assistant')
      setPendingIntent(lastAssistant?.pendingIntent || null)
      setInput('')
      setSessionId(targetId)
    } catch (e) {
      showToast(`会话加载失败：${e.message}`, 'error')
    }
  }

  // 重命名会话（回答生成中禁止操作）
  const openRename = (session) => {
    if (thinking) return
    setRenameTarget(session)
    setRenameValue(session.title)
  }

  const submitRename = async () => {
    const target = renameTarget
    const title = renameValue.trim()
    setRenameTarget(null)
    setRenameValue('')
    if (!target || !title || title === target.title) return
    try {
      await renameSessionApi(target.session_id, title)
      refreshSessions()
      showToast('已重命名')
    } catch (e) {
      showToast(`重命名失败：${e.message}`, 'error')
    }
  }

  // 删除会话（回答生成中禁止操作）；删除当前会话时回到新建态
  const openDelete = (session) => {
    if (thinking) return
    setDeleteTargetId(session.session_id)
  }

  const submitDelete = async () => {
    const targetId = deleteTargetId
    setDeleteTargetId(null)
    if (!targetId) return
    try {
      await deleteSessionApi(targetId)
      if (targetId === sessionId) startNewSession()
      refreshSessions()
      showToast('会话已删除')
    } catch (e) {
      showToast(`删除失败：${e.message}`, 'error')
    }
  }

  return (
    <section className="px-4 pb-4 pt-2 md:px-8 md:pb-8 md:pt-4 max-w-[1440px] mx-auto">
      <div className="flex flex-col lg:flex-row gap-2">
        {/* 对话区：小屏占满整行；新建对话在 lg 以上移入右侧会话历史面板 */}
        <div className="relative rounded-xl border border-slate-200 bg-white shadow-sm flex flex-col h-[calc(100vh-5.5rem)] md:h-[calc(100vh-8rem)] min-h-[440px] flex-1 min-w-0">
          <button
            onClick={() => setConfirmOpen(true)}
            title="新建对话"
            aria-label="新建对话"
            className="absolute right-3 top-3 z-10 flex h-9 w-9 items-center justify-center rounded-full border border-slate-300 bg-white/95 text-slate-600 shadow-sm hover:bg-slate-50 hover:text-slate-900 lg:hidden"
          >
            <Icon icon="solar:add-circle-outline" width={18} />
          </button>

          <div ref={listRef} className="flex-1 overflow-y-auto px-4 pb-4 pt-14 lg:pt-4 space-y-4">
            {messages.length === 0 && !thinking ? (
              <div>
                <div className="rounded-2xl rounded-tl-sm bg-slate-50 px-4 py-3 text-sm leading-6 text-slate-700">
                  您好，我可以回答招聘制度相关问题：岗位要求、面试评价、流程规则与系统操作等。
                  答案会附带知识来源，检索不到依据时不会臆测。
                </div>
                <div className="mt-5 text-xs font-medium text-slate-500">可以这样问</div>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  {QUICK_QUESTIONS.map((question) => (
                    <button
                      key={question}
                      onClick={() => ask(question)}
                      className="rounded-lg border border-slate-200 bg-white px-3 py-2.5 text-left text-sm text-slate-700 hover:border-cyan-200 hover:bg-cyan-50"
                    >
                      <Icon
                        icon="solar:magic-stick-3-outline"
                        width={15}
                        className="mr-1.5 text-cyan-600"
                      />
                      {question}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((message) =>
                message.role === 'user' ? (
                  <div key={message.id} className="flex justify-end">
                    <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-slate-900 px-4 py-2.5 text-sm leading-6 text-white">
                      {message.text}
                    </div>
                  </div>
                ) : (
                  <div key={message.id} className="flex justify-start">
                    <div className="max-w-[92%] rounded-2xl rounded-tl-sm border border-slate-200 bg-slate-50 px-4 py-3">
                      {message.category === 'out_of_scope' || message.category === 'ambiguous' ? (
                        <FixedBubble
                          message={{ ...message, onPickOption: pickOption }}
                        />
                      ) : (
                        <AnswerCard message={message} onCitationClick={handleCitationClick} />
                      )}
                    </div>
                  </div>
                ),
              )
            )}

            {thinking && (
              <div className="flex justify-start">
                <div className="rounded-2xl rounded-tl-sm bg-slate-50 px-4 py-3 text-sm text-slate-500">
                  <Icon
                    icon="solar:refresh-circle-outline"
                    width={16}
                    className="mr-1.5 inline animate-spin"
                  />
                  正在检索制度并生成回答…
                </div>
              </div>
            )}
          </div>

          <div className="border-t border-slate-200 p-3 md:p-4">
            <div className="flex items-end gap-2">
              <textarea
                rows={1}
                value={input}
                disabled={thinking}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    ask()
                  }
                }}
                placeholder="输入招聘制度相关问题，Enter 发送 / Shift+Enter 换行"
                className="flex-1 resize-none rounded-lg border border-slate-300 px-3 py-2 text-xs leading-5 outline-none placeholder:text-slate-400 focus:border-cyan-500 focus:ring-2 focus:ring-cyan-100 disabled:bg-slate-50 disabled:text-slate-400"
              />
              <button
                onClick={() => ask()}
                disabled={thinking || !input.trim()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Icon icon="solar:send-rounded" width={17} />
                发送
              </button>
            </div>
            <p className="mt-2 text-xs text-slate-400">
              回答由知识库生成，涉及能力判定与流程裁决请以已发布标准或最新制度文件为准。
            </p>
          </div>
        </div>

        {/* 右侧会话历史面板：lg 以上显示 */}
        <aside className="hidden lg:flex flex-col w-72 flex-none rounded-xl border border-slate-200 bg-white shadow-sm h-[calc(100vh-8rem)] min-h-[440px]">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5">
            <div className="flex items-baseline gap-2">
              <h2 className="font-bold text-slate-900">会话历史</h2>
              <span className="text-xs text-slate-400">{sessions.length}</span>
            </div>
            <button
              onClick={() => setConfirmOpen(true)}
              title="新建对话"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
            >
              <Icon icon="solar:add-circle-outline" width={15} />
              新建
            </button>
          </div>
          <div className="px-4 pt-3">
            <input
              value={sessionKeyword}
              onChange={(e) => setSessionKeyword(e.target.value)}
              placeholder="搜索会话标题"
              className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs outline-none placeholder:text-slate-400 focus:border-cyan-500 focus:ring-2 focus:ring-cyan-100"
            />
          </div>
          <div className="flex-1 space-y-1 overflow-y-auto px-2 py-3">
            {sessionsLoading && (
              <div className="px-4 py-6 text-center text-xs text-slate-400">加载中…</div>
            )}
            {!sessionsLoading && sessions.length === 0 && (
              <div className="px-4 py-8 text-center">
                <Icon icon="solar:chat-line-message-outline" width={28} className="mx-auto text-slate-300" />
                <p className="mt-2 text-xs text-slate-500">{sessionKeyword ? '没有匹配的会话' : '暂无会话记录'}</p>
                <p className="mt-1 text-xs text-slate-400">{sessionKeyword ? '换个关键词试试' : '发起提问后会自动保存'}</p>
              </div>
            )}
            {sessions.map((s) => {
              const active = s.session_id === sessionId
              return (
                <div key={s.session_id} className="group relative">
                  <button
                    onClick={() => openSession(s.session_id)}
                    disabled={thinking}
                    title={thinking ? '回答生成中，暂不能切换会话' : undefined}
                    className={`w-full rounded-lg border-l-2 px-3 py-2.5 text-left transition-colors ${
                      active
                        ? 'border-cyan-500 bg-slate-50'
                        : 'border-transparent hover:bg-slate-50'
                    } ${thinking && !active ? 'cursor-not-allowed opacity-50' : ''}`}
                  >
                    <div className={`truncate text-sm ${active ? 'font-medium text-slate-900' : 'text-slate-700'}`}>
                      {s.title}
                    </div>
                    <div className="mt-0.5 text-xs text-slate-400">{fmtSessionTime(s.last_message_at)}</div>
                  </button>
                  <div className="absolute right-2 top-2 hidden gap-1 group-hover:flex">
                    <button
                      onClick={() => openRename(s)}
                      title="重命名"
                      className="rounded border border-slate-200 bg-white p-1 text-slate-400 shadow-sm hover:text-slate-700"
                    >
                      <Icon icon="solar:pen-outline" width={13} />
                    </button>
                    <button
                      onClick={() => openDelete(s)}
                      title="删除会话"
                      className="rounded border border-slate-200 bg-white p-1 text-slate-400 shadow-sm hover:text-rose-600"
                    >
                      <Icon icon="solar:trash-bin-trash-outline" width={13} />
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
          <p className="border-t border-slate-200 px-4 py-3 text-xs text-slate-400">
            会话自动保存，可随时切换、搜索或重命名。
          </p>
        </aside>
      </div>

      <Modal open={confirmOpen} onClose={() => setConfirmOpen(false)}>
        <ModalHeader
          title="新建对话"
          subtitle="将清空当前对话与追问上下文"
          onClose={() => setConfirmOpen(false)}
        />
        <div className="px-6 py-5 text-sm leading-6 text-slate-600">
          当前对话已自动保存，可随时在右侧会话历史中找回。确认开始新的对话？
        </div>
        <div className="flex justify-end gap-2 border-t border-slate-200 px-6 py-4">
          <button
            onClick={() => setConfirmOpen(false)}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm text-slate-600 hover:bg-slate-50"
          >
            取消
          </button>
          <button
            onClick={resetSession}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            确认新建
          </button>
        </div>
      </Modal>

      {/* 重命名会话弹窗 */}
      <Modal open={Boolean(renameTarget)} onClose={() => setRenameTarget(null)}>
        <ModalHeader
          title="重命名会话"
          subtitle={renameTarget?.title}
          onClose={() => setRenameTarget(null)}
        />
        <div className="px-6 py-5">
          <input
            autoFocus
            value={renameValue}
            onChange={(e) => setRenameValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') submitRename()
            }}
            maxLength={128}
            placeholder="输入新的会话标题"
            className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none placeholder:text-slate-400 focus:border-cyan-500 focus:ring-2 focus:ring-cyan-100"
          />
        </div>
        <div className="flex justify-end gap-2 border-t border-slate-200 px-6 py-4">
          <button
            onClick={() => setRenameTarget(null)}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm text-slate-600 hover:bg-slate-50"
          >
            取消
          </button>
          <button
            onClick={submitRename}
            disabled={!renameValue.trim()}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
          >
            保存
          </button>
        </div>
      </Modal>

      {/* 删除会话确认弹窗 */}
      <Modal open={Boolean(deleteTargetId)} onClose={() => setDeleteTargetId(null)}>
        <ModalHeader
          title="删除会话"
          subtitle="删除后将不再显示在会话历史中"
          onClose={() => setDeleteTargetId(null)}
        />
        <div className="px-6 py-5 text-sm leading-6 text-slate-600">
          确认删除该会话？删除后无法恢复。
        </div>
        <div className="flex justify-end gap-2 border-t border-slate-200 px-6 py-4">
          <button
            onClick={() => setDeleteTargetId(null)}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm text-slate-600 hover:bg-slate-50"
          >
            取消
          </button>
          <button
            onClick={submitDelete}
            className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-medium text-white hover:bg-rose-500"
          >
            删除
          </button>
        </div>
      </Modal>
    </section>
  )
}
