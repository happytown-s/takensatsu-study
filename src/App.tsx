import { useState, useCallback, useEffect } from 'react'
import type { Question, CalcQuestion } from './types'
import TextbookSelect from './components/TextbookSelect'
import TextbookView from './components/TextbookView'
import textbookBrokerageLaw from './data/textbook-brokerage-law.json'
import textbookPropertyRights from './data/textbook-property-rights.json'
import textbookContracts from './data/textbook-contracts.json'
import textbookLease from './data/textbook-lease.json'
import textbookRegistrationLaw from './data/textbook-registration-law.json'
import textbookBuildingStandards from './data/textbook-building-standards.json'
import textbookCityPlanning from './data/textbook-city-planning.json'
import textbookRealEstateTax from './data/textbook-real-estate-tax.json'
import textbookGiftInheritanceTax from './data/textbook-gift-inheritance-tax.json'
import textbookCondominiumLaw from './data/textbook-condominium-law.json'
import textbookBusinessPractice from './data/textbook-business-practice.json'

type Tab = 'quiz' | 'calc' | 'progress'
type Mode = 'drill' | 'exam' | 'review'

function shuffle<T>(arr: T[]): T[] {
  const a = [...arr]
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]]
  }
  return a
}

// Add IDs to raw data
function loadExamData(): Question[] {
  // @ts-expect-error dynamic import
  const raw = require('./data/takensatsu-exam.json') as (Omit<Question, 'id'> & { id?: number })[]
  return raw.map((q, i) => ({ ...q, id: q.id ?? i }))
}

function loadCalcData(): CalcQuestion[] {
  // @ts-expect-error dynamic import
  const raw = require('./data/calc-training.json') as (Omit<CalcQuestion, 'id'> & { id?: number })[]
  return raw.map((q, i) => ({ ...q, id: q.id ?? i }))
}

const examData = loadExamData()
const calcData = loadCalcData()
const categories = [...new Set(examData.map(q => q.category))]

const textbookCategories = [
  { id: 'brokerage-law', title: '宅建業法', file: textbookBrokerageLaw, icon: '🏛️', examCategory: '宅建業法' },
  { id: 'property-rights', title: '民法（物権）', file: textbookPropertyRights, icon: '🏠', examCategory: '民法（物権）' },
  { id: 'contracts', title: '民法（契約）', file: textbookContracts, icon: '📝', examCategory: '民法（契約）' },
  { id: 'lease', title: '民法（賃貸借）', file: textbookLease, icon: '🔑', examCategory: '民法（賃貸借）' },
  { id: 'registration-law', title: '不動産登記法', file: textbookRegistrationLaw, icon: '📋', examCategory: '不動産登記法' },
  { id: 'building-standards', title: '建築基準法', file: textbookBuildingStandards, icon: '🏗️', examCategory: '建築基準法' },
  { id: 'city-planning', title: '都市計画法', file: textbookCityPlanning, icon: '🗺️', examCategory: '都市計画法' },
  { id: 'real-estate-tax', title: '不動産の税金', file: textbookRealEstateTax, icon: '💰', examCategory: '不動産の税金' },
  { id: 'gift-inheritance-tax', title: '贈与税・相続税', file: textbookGiftInheritanceTax, icon: '🎁', examCategory: '贈与税・相続税' },
  { id: 'condominium-law', title: '区分所有法', file: textbookCondominiumLaw, icon: '🏢', examCategory: '区分所有法' },
  { id: 'business-practice', title: '宅建業規制', file: textbookBusinessPractice, icon: '⚖️', examCategory: '宅建業規制' },
]

export default function App() {
  const [tab, setTab] = useState<Tab>('quiz')

  return (
    <div className="min-h-screen bg-bg">
      <header className="sticky top-0 z-50 bg-bg-card border-b border-border px-4 py-3">
        <h1 className="text-xl font-bold text-primary">宅建勉強</h1>
        <p className="text-xs text-text-muted">宅地建物取引士試験対策</p>
      </header>

      <nav className="flex border-b border-border bg-bg-card">
        {(['quiz', 'calc', 'progress'] as Tab[]).map(t => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`flex-1 py-3 text-sm font-medium transition-colors ${
              tab === t
                ? 'text-primary border-b-2 border-primary'
                : 'text-text-muted hover:text-text'
            }`}
          >
            {t === 'quiz' ? '問題集' : t === 'calc' ? '計算トレーニング' : '進捗'}
          </button>
        ))}
      </nav>

      <main className="max-w-2xl mx-auto px-4 py-6">
        {tab === 'quiz' && <Quiz categories={categories} examData={examData} />}
        {tab === 'calc' && <CalcTraining />}
        {tab === 'progress' && <Progress categories={categories} />}
      </main>
    </div>
  )
}

function Quiz({ categories, examData }: { categories: string[]; examData: Question[] }) {
  const [mode, setMode] = useState<Mode | null>(null)
  const [selectedCats, setSelectedCats] = useState<Set<string>>(new Set(categories))
  const [questions, setQuestions] = useState<Question[]>([])
  const [current, setCurrent] = useState(0)
  const [selected, setSelected] = useState<number | null>(null)
  const [score, setScore] = useState({ correct: 0, wrong: 0 })
  const [answered, setAnswered] = useState(false)
  const [showExplanation, setShowExplanation] = useState(false)
  const [reviewSet, setReviewSet] = useState<Set<number>>(() => {
    try {
      const saved = localStorage.getItem('takensatsu-review')
      return saved ? new Set(JSON.parse(saved) as number[]) : new Set<number>()
    } catch { return new Set<number>() }
  })
  const [textbookView, setTextbookView] = useState<'select' | 'topics' | null>(null)
  const [textbookCategoryId, setTextbookCategoryId] = useState<string | null>(null)
  const [textbookTopics, setTextbookTopics] = useState<any[]>([])
  const [textbookTitle, setTextbookTitle] = useState('')
  const [textbookExamCategory, setTextbookExamCategory] = useState('')

  const toggleCat = useCallback((cat: string) => {
    setSelectedCats(prev => {
      const next = new Set(prev)
      if (next.has(cat)) next.delete(cat)
      else next.add(cat)
      return next
    })
  }, [])

  const finishSession = useCallback((modeLabel: string, total: number, correct: number, wrong: number) => {
    try {
      const raw = localStorage.getItem('takensatsu-history')
      const history: { id: number; ts: number; correct: number; wrong: number; total: number; mode: string }[] = raw ? JSON.parse(raw) : []
      history.push({ id: Date.now(), ts: Date.now(), correct, wrong, total, mode: modeLabel })
      localStorage.setItem('takensatsu-history', JSON.stringify(history))
    } catch { /* ignore */ }
    setMode(null)
  }, [])

  const startDrill = useCallback(() => {
    const pool = examData.filter(q => selectedCats.has(q.category))
    setQuestions(shuffle(pool).slice(0, 20))
    setCurrent(0); setScore({ correct: 0, wrong: 0 }); setSelected(null); setAnswered(false); setShowExplanation(false); setMode('drill')
  }, [selectedCats])

  const startExam = useCallback(() => {
    const pool = examData.filter(q => selectedCats.has(q.category))
    setQuestions(shuffle(pool).slice(0, 50))
    setCurrent(0); setScore({ correct: 0, wrong: 0 }); setSelected(null); setAnswered(false); setShowExplanation(false); setMode('exam')
  }, [selectedCats])

  const startReview = useCallback(() => {
    const pool = examData.filter(q => reviewSet.has(q.id))
    if (pool.length === 0) return
    setQuestions(shuffle(pool))
    setCurrent(0); setScore({ correct: 0, wrong: 0 }); setSelected(null); setAnswered(false); setShowExplanation(false); setMode('review')
  }, [reviewSet])

  const handleSelect = useCallback((idx: number) => {
    if (answered) return
    setSelected(idx); setAnswered(true)
    const q = questions[current]
    const isCorrect = q.options[idx].correct
    let newScore = score
    if (isCorrect) {
      newScore = { ...score, correct: score.correct + 1 }
      const nextReview = new Set(reviewSet); nextReview.delete(q.id); setReviewSet(nextReview)
    } else {
      newScore = { ...score, wrong: score.wrong + 1 }
      const nextReview = new Set(reviewSet); nextReview.add(q.id); setReviewSet(nextReview)
    }
    setScore(newScore)
    try { localStorage.setItem('takensatsu-review', JSON.stringify([...(isCorrect ? (() => { const s = new Set(reviewSet); s.delete(q.id); return s })() : (() => { const s = new Set(reviewSet); s.add(q.id); return s })())])) } catch { /* */ }
    setShowExplanation(true)
  }, [answered, questions, current, reviewSet, score])

  const next = useCallback(() => {
    if (current + 1 >= questions.length) {
      finishSession(mode!, questions.length, score.correct, score.wrong)
      return
    }
    setCurrent(prev => prev + 1); setSelected(null); setAnswered(false); setShowExplanation(false)
  }, [current, questions.length, mode, score, finishSession])

  const handleTextbookSelect = useCallback((categoryId: string) => {
    const cat = textbookCategories.find(c => c.id === categoryId)
    if (!cat) return
    setTextbookCategoryId(categoryId)
    setTextbookTitle(cat.title)
    setTextbookExamCategory(cat.examCategory)
    setTextbookTopics(cat.file)
    setTextbookView('topics')
  }, [])

  const handleTextbookBack = useCallback(() => {
    if (textbookView === 'topics') {
      setTextbookView('select')
      setTextbookCategoryId(null)
      setTextbookTopics([])
    } else {
      setTextbookView(null)
    }
  }, [textbookView])

  const handleTextbookPractice = useCallback((catName: string) => {
    const pool = examData.filter(q => q.category === catName)
    if (pool.length === 0) return
    setSelectedCats(new Set([catName]))
    setQuestions(shuffle(pool).slice(0, 20))
    setCurrent(0); setScore({ correct: 0, wrong: 0 }); setSelected(null); setAnswered(false); setShowExplanation(false); setMode('drill')
    setTextbookView(null)
    setTextbookCategoryId(null)
    setTextbookTopics([])
  }, [examData])

  if (textbookView === 'select') {
    const textbookCatInfo = textbookCategories.map(c => ({
      id: c.id,
      name: c.title,
      icon: c.icon,
      questionCount: examData.filter(q => q.category === c.examCategory).length,
      topicCount: (c.file as any[]).length,
      slug: c.id,
    }))
    return (
      <TextbookSelect
        onSelect={(catId) => handleTextbookSelect(catId)}
        onBack={handleTextbookBack}
        categories={textbookCatInfo}
      />
    )
  }

  if (textbookView === 'topics' && textbookCategoryId) {
    const cat = textbookCategories.find(c => c.id === textbookCategoryId)
    return (
      <TextbookView
        topics={textbookTopics}
        title={textbookTitle}
        category={textbookExamCategory}
        onBack={handleTextbookBack}
        onPractice={handleTextbookPractice}
      />
    )
  }

  if (!mode) {
    return (
      <div className="space-y-6">
        <h2 className="text-lg font-semibold">問題集モード</h2>
        <div className="space-y-2">
          <h3 className="text-sm text-text-muted">カテゴリ</h3>
          <div className="flex flex-wrap gap-2">
            <button onClick={() => setSelectedCats(selectedCats.size === categories.length ? new Set<string>() : new Set(categories))}
              className="px-3 py-1 rounded text-xs font-medium transition-colors"
              style={{ background: selectedCats.size === categories.length ? '#d35400' : '#2a3a5e', color: selectedCats.size === categories.length ? '#fff' : '#8899aa' }}>
              {selectedCats.size === categories.length ? '全て解除' : '全て選択'}
            </button>
            {categories.map(cat => (
              <button key={cat} onClick={() => toggleCat(cat)}
                className="px-3 py-1 rounded text-xs font-medium transition-colors"
                style={{ background: selectedCats.has(cat) ? '#d35400' : '#2a3a5e', color: selectedCats.has(cat) ? '#fff' : '#8899aa' }}>
                {cat.split('(')[0].trim()}
              </button>
            ))}
          </div>
        </div>
        <div className="space-y-3">
          <button onClick={startDrill} className="w-full py-3 rounded-lg bg-primary text-white font-semibold hover:bg-primary-dark transition-colors">ドリル (20問)</button>
          <button onClick={startExam} className="w-full py-3 rounded-lg bg-bg-card border border-border text-text font-semibold hover:bg-bg-hover transition-colors">模擬試験 (50問)</button>
          <button onClick={startReview} disabled={reviewSet.size === 0} className="w-full py-3 rounded-lg bg-bg-card border border-border text-text font-semibold hover:bg-bg-hover transition-colors disabled:opacity-40 disabled:cursor-not-allowed">間違えた問題を復習 ({reviewSet.size})</button>
          <button onClick={() => setTextbookView('select')} className="w-full py-3 rounded-lg bg-bg-card border border-border text-text font-semibold hover:bg-bg-hover transition-colors">📖 テキストブック</button>
        </div>
        <p className="text-xs text-text-muted">{selectedCats.size} カテゴリ, {examData.filter(q => selectedCats.has(q.category)).length} 問</p>
      </div>
    )
  }

  const q = questions[current]
  if (!q) return null
  const isCorrect = selected !== null && q.options[selected].correct

  return (
    <div className="space-y-4">
      <div className="flex justify-between items-center text-sm text-text-muted">
        <span>{mode === 'review' ? '復習' : mode === 'drill' ? 'ドリル' : '試験'} - {current + 1}/{questions.length}</span>
        <span className="text-primary">{q.category.split('(')[0].trim()}</span>
      </div>
      <div className="w-full bg-bg-card rounded-full h-2">
        <div className="bg-primary rounded-full h-2 transition-all" style={{ width: `${((current + 1) / questions.length) * 100}%` }} />
      </div>
      <p className="text-base font-medium leading-relaxed">{q.question}</p>
      <div className="space-y-2">
        {q.options.map((opt, idx) => {
          let bg = '#16213e', border = '#2a3a5e'
          if (answered) {
            if (opt.correct) { bg = '#1b3a2a'; border = '#27ae60' }
            else if (idx === selected) { bg = '#3a1b1b'; border = '#e74c3c' }
          } else if (idx === selected) { bg = '#1a2744'; border = '#e67e22' }
          return (
            <button key={idx} onClick={() => handleSelect(idx)} className="w-full text-left p-3 rounded-lg border transition-colors" style={{ background: bg, borderColor: border }}>
              <span className="text-sm">{opt.text}</span>
            </button>
          )
        })}
      </div>
      {showExplanation && (
        <div className="p-4 rounded-lg bg-bg-card border border-border space-y-2">
          <p className={`text-sm font-semibold ${isCorrect ? 'text-green-400' : 'text-red-400'}`}>{isCorrect ? '正解!' : '不正解'}</p>
          <p className="text-sm text-text leading-relaxed">{q.explanation}</p>
        </div>
      )}
      {answered && (
        <button onClick={next} className="w-full py-3 rounded-lg bg-primary text-white font-semibold hover:bg-primary-dark transition-colors">
          {current + 1 >= questions.length ? '終了' : '次へ'}
        </button>
      )}
      <div className="flex gap-4 text-sm text-text-muted">
        <span className="text-green-400">正解: {score.correct}</span>
        <span className="text-red-400">不正解: {score.wrong}</span>
      </div>
    </div>
  )
}

function CalcTraining() {
  const [current, setCurrent] = useState(0)
  const [selected, setSelected] = useState<number | null>(null)
  const [answered, setAnswered] = useState(false)
  const [showCheatsheet, setShowCheatsheet] = useState(false)
  const [score, setScore] = useState({ correct: 0, wrong: 0 })
  const [catFilter, setCatFilter] = useState<string | null>(null)

  const calcCategories = [...new Set(calcData.map(q => q.category))]
  const filtered = catFilter ? calcData.filter(q => q.category === catFilter) : calcData
  const q = filtered[current]

  const handleSelect = useCallback((idx: number) => {
    if (answered || !q) return
    setSelected(idx); setAnswered(true)
    if (q.options[idx].correct) setScore(prev => ({ ...prev, correct: prev.correct + 1 }))
    else setScore(prev => ({ ...prev, wrong: prev.wrong + 1 }))
  }, [answered, q])

  const next = useCallback(() => {
    if (current + 1 >= filtered.length) setCurrent(0)
    else setCurrent(prev => prev + 1)
    setSelected(null); setAnswered(false)
  }, [current, filtered.length])

  if (!q) return <p className="text-text-muted">このカテゴリには問題がありません。</p>
  const isCorrect = selected !== null && q.options[selected].correct

  return (
    <div className="space-y-4">
      <h2 className="text-lg font-semibold">計算トレーニング</h2>
      <div className="flex flex-wrap gap-2">
        <button onClick={() => { setCatFilter(null); setCurrent(0); setSelected(null); setAnswered(false) }}
          className="px-3 py-1 rounded text-xs font-medium" style={{ background: !catFilter ? '#d35400' : '#2a3a5e', color: !catFilter ? '#fff' : '#8899aa' }}>
          全問 ({calcData.length})
        </button>
        {calcCategories.map(cat => (
          <button key={cat} onClick={() => { setCatFilter(cat); setCurrent(0); setSelected(null); setAnswered(false) }}
            className="px-3 py-1 rounded text-xs font-medium" style={{ background: catFilter === cat ? '#d35400' : '#2a3a5e', color: catFilter === cat ? '#fff' : '#8899aa' }}>
            {cat.split('(')[0].trim()}
          </button>
        ))}
      </div>
      <div className="flex justify-between items-center text-sm text-text-muted">
        <span>{current + 1}/{filtered.length}</span>
        <span className="text-primary">{q.category.split('(')[0].trim()}</span>
      </div>
      <p className="text-base font-medium leading-relaxed">{q.question}</p>
      <div className="space-y-2">
        {q.options.map((opt, idx) => {
          let bg = '#16213e', border = '#2a3a5e'
          if (answered) {
            if (opt.correct) { bg = '#1b3a2a'; border = '#27ae60' }
            else if (idx === selected) { bg = '#3a1b1b'; border = '#e74c3c' }
          }
          return (
            <button key={idx} onClick={() => handleSelect(idx)} className="w-full text-left p-3 rounded-lg border transition-colors" style={{ background: bg, borderColor: border }}>
              <span className="text-sm">{opt.text}</span>
            </button>
          )
        })}
      </div>
      {answered && (
        <>
          <div className="p-4 rounded-lg bg-bg-card border border-border space-y-2">
            <p className={`text-sm font-semibold ${isCorrect ? 'text-green-400' : 'text-red-400'}`}>{isCorrect ? '正解!' : '不正解'}</p>
            <p className="text-sm text-text leading-relaxed whitespace-pre-line">{q.explanation}</p>
          </div>
          {showCheatsheet && q.cheatsheet && (
            <div className="p-4 rounded-lg bg-bg-card border border-primary/30">
              <p className="text-xs font-semibold text-primary mb-2">チートシート</p>
              <p className="text-sm text-text whitespace-pre-line">{q.cheatsheet}</p>
            </div>
          )}
          <div className="flex gap-3">
            <button onClick={() => setShowCheatsheet(!showCheatsheet)} className="flex-1 py-2 rounded-lg bg-bg-card border border-border text-sm text-text hover:bg-bg-hover transition-colors">
              {showCheatsheet ? '非表示' : '表示'} - チートシート
            </button>
            <button onClick={next} className="flex-1 py-2 rounded-lg bg-primary text-white text-sm font-semibold hover:bg-primary-dark transition-colors">
              {current + 1 >= filtered.length ? '最初に戻る' : '次へ'}
            </button>
          </div>
        </>
      )}
      <div className="flex gap-4 text-sm text-text-muted">
        <span className="text-green-400">正解: {score.correct}</span>
        <span className="text-red-400">不正解: {score.wrong}</span>
      </div>
    </div>
  )
}

interface HistoryEntry { id: number; ts: number; correct: number; wrong: number; total: number; mode: string }

function Progress({ categories }: { categories: string[] }) {
  const [history, setHistory] = useState<HistoryEntry[]>(() => {
    try { const s = localStorage.getItem('takensatsu-history'); return s ? JSON.parse(s) : [] } catch { return [] }
  })
  const [reviewCount] = useState(() => {
    try { const s = localStorage.getItem('takensatsu-review'); return s ? (JSON.parse(s) as number[]).length : 0 } catch { return 0 }
  })

  const totalCorrect = history.reduce((a, h) => a + h.correct, 0)
  const totalWrong = history.reduce((a, h) => a + h.wrong, 0)
  const totalAnswered = totalCorrect + totalWrong
  const overallRate = totalAnswered > 0 ? Math.round((totalCorrect / totalAnswered) * 100) : 0

  const clearHistory = () => {
    localStorage.removeItem('takensatsu-history')
    localStorage.removeItem('takensatsu-review')
    setHistory([])
  }

  return (
    <div className="space-y-6">
      <h2 className="text-lg font-semibold">進捗</h2>
      <div className="grid grid-cols-2 gap-3">
        <div className="p-4 rounded-lg bg-bg-card border border-border text-center">
          <p className="text-2xl font-bold text-primary">{overallRate}%</p>
          <p className="text-xs text-text-muted">全体正答率</p>
        </div>
        <div className="p-4 rounded-lg bg-bg-card border border-border text-center">
          <p className="text-2xl font-bold text-text">{totalAnswered}</p>
          <p className="text-xs text-text-muted">解答数</p>
        </div>
        <div className="p-4 rounded-lg bg-bg-card border border-border text-center">
          <p className="text-2xl font-bold text-green-400">{totalCorrect}</p>
          <p className="text-xs text-text-muted">正解数</p>
        </div>
        <div className="p-4 rounded-lg bg-bg-card border border-border text-center">
          <p className="text-2xl font-bold text-red-400">{reviewCount}</p>
          <p className="text-xs text-text-muted">復習対象</p>
        </div>
      </div>
      <div className="space-y-2">
        <h3 className="text-sm font-semibold text-text-muted">カテゴリ別問題数</h3>
        {categories.map(cat => (
          <div key={cat} className="flex justify-between items-center p-2 rounded bg-bg-card">
            <span className="text-sm text-text">{cat.split('(')[0].trim()}</span>
            <span className="text-xs text-text-muted">{examData.filter(q => q.category === cat).length} 問</span>
          </div>
        ))}
      </div>
      {history.length > 0 && (
        <>
          <div className="space-y-2">
            <h3 className="text-sm font-semibold text-text-muted">最近のセッション</h3>
            {history.slice(-10).reverse().map(h => (
              <div key={h.id} className="flex justify-between items-center p-2 rounded bg-bg-card">
                <div>
                  <p className="text-sm text-text">{h.mode} - {h.total} 問</p>
                  <p className="text-xs text-text-muted">{new Date(h.ts).toLocaleString()}</p>
                </div>
                <span className={`text-sm font-semibold ${h.correct / h.total >= 0.7 ? 'text-green-400' : 'text-red-400'}`}>
                  {Math.round((h.correct / h.total) * 100)}%
                </span>
              </div>
            ))}
          </div>
          <button onClick={clearHistory} className="w-full py-2 rounded-lg bg-bg-card border border-red-900/50 text-red-400 text-sm hover:bg-bg-hover transition-colors">履歴を全て消去</button>
        </>
      )}
      <div className="text-xs text-text-muted text-center py-4">{examData.length} 問合計 | 進捗はlocalStorageに保存</div>
    </div>
  )
}
