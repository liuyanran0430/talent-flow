import { AppProvider, useApp } from './context/AppContext'
import Sidebar from './components/Sidebar'
import MobileHeader from './components/MobileHeader'
import Header from './components/Header'
import Jobs from './pages/Jobs'
import Requirements from './pages/Requirements'
import ImportResume from './pages/ImportResume'
import Candidates from './pages/Candidates'
import Report from './pages/Report'
import KnowledgeQA from './pages/KnowledgeQA'
import Login from './pages/Login'

function Pages() {
  const { user, section } = useApp()
  // 面试官不可见页面兜底：直接访问时落回候选人管理
  const allowed = user?.role === 'interviewer' && !['candidates', 'report', 'qa'].includes(section)
  switch (allowed ? 'candidates' : section) {
    case 'jobs':
      return <Jobs />
    case 'requirements':
      return <Requirements />
    case 'import':
      return <ImportResume />
    case 'candidates':
      return <Candidates />
    case 'report':
      return <Report />
    case 'qa':
      return <KnowledgeQA />
    default:
      return <Jobs />
  }
}

function Shell() {
  const { user } = useApp()
  // 未登录只渲染登录页，不加载任何业务数据
  if (!user) return <Login />
  return (
    <div className="min-h-screen flex">
      <Sidebar />
      <div className="flex-1 min-w-0 flex flex-col">
        <MobileHeader />
        <main className="flex-1 min-w-0">
          <Header />
          <Pages />
        </main>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <AppProvider>
      <Shell />
    </AppProvider>
  )
}
