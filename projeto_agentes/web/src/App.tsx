import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import {
  ArrowDownLeft,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  Banknote,
  Bot,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  CircleUserRound,
  CreditCard,
  Home,
  Landmark,
  LoaderCircle,
  LockKeyhole,
  MessageCircle,
  MoreHorizontal,
  PieChart,
  RefreshCw,
  Search,
  Send,
  Settings,
  ShieldCheck,
  Sparkles,
  WalletCards,
  X,
} from 'lucide-react'
import {
  api,
  type Category,
  type Health,
  type LocalSettings,
  type Overview,
  type Summary,
  type Transaction,
  type TransactionsResult,
} from './api'
import './App.css'

type Screen = 'welcome' | 'home' | 'transactions' | 'summaries' | 'assistant' | 'settings'

const navigation = [
  { id: 'home', label: 'Início', icon: Home },
  { id: 'transactions', label: 'Transações', icon: WalletCards },
  { id: 'summaries', label: 'Resumos', icon: PieChart },
  { id: 'assistant', label: 'Assistente', icon: Sparkles },
  { id: 'settings', label: 'Ajustes', icon: Settings },
] as const

const brl = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' })
const dateFormat = new Intl.DateTimeFormat('pt-BR', { day: '2-digit', month: 'short' })
const fullDate = new Intl.DateTimeFormat('pt-BR', { day: '2-digit', month: 'long', year: 'numeric' })
const monthFormat = new Intl.DateTimeFormat('pt-BR', { month: 'long', year: 'numeric' })

function money(value: number | null | undefined) {
  return brl.format(value ?? 0)
}

function moneyOrDash(value: number | null | undefined) {
  return value === undefined || value === null ? 'R$ —' : money(value)
}

function transactionDate(value: string) {
  const parsed = new Date(`${value}T12:00:00`)
  return Number.isNaN(parsed.getTime()) ? value : dateFormat.format(parsed)
}

function monthLabel(value: string) {
  const [year, month] = value.split('-').map(Number)
  return monthFormat.format(new Date(year, month - 1, 1))
}

function monthStart() {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
}

function friendlyError(error: unknown) {
  return error instanceof Error ? error.message : 'O serviço local não respondeu.'
}

function App() {
  const [screen, setScreen] = useState<Screen>(() =>
    localStorage.getItem('prisma-web-welcome-seen') ? 'home' : 'welcome',
  )
  const [health, setHealth] = useState<Health | null>(null)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [settings, setSettings] = useState<LocalSettings | null>(null)
  const [apiError, setApiError] = useState('')
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    const [healthResult, overviewResult, settingsResult] = await Promise.allSettled([
      api.health(),
      api.overview(),
      api.settings(),
    ])
    if (healthResult.status === 'fulfilled') setHealth(healthResult.value)
    if (overviewResult.status === 'fulfilled') setOverview(overviewResult.value)
    if (settingsResult.status === 'fulfilled') setSettings(settingsResult.value)
    const failed = [healthResult, overviewResult, settingsResult].find((result) => result.status === 'rejected')
    setApiError(failed?.status === 'rejected' ? friendlyError(failed.reason) : '')
    setLoading(false)
  }, [])

  useEffect(() => {
    let active = true
    void Promise.allSettled([api.health(), api.overview(), api.settings()]).then((results) => {
      if (!active) return
      const [healthResult, overviewResult, settingsResult] = results
      if (healthResult.status === 'fulfilled') setHealth(healthResult.value)
      if (overviewResult.status === 'fulfilled') setOverview(overviewResult.value)
      if (settingsResult.status === 'fulfilled') setSettings(settingsResult.value)
      const failed = results.find((result) => result.status === 'rejected')
      setApiError(failed?.status === 'rejected' ? friendlyError(failed.reason) : '')
      setLoading(false)
    })
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!settings?.sync.running) return
    let active = true
    const poll = () => {
      void api.settings().then((value) => {
        if (active) setSettings(value)
      }).catch((error: unknown) => {
        if (active) setApiError(friendlyError(error))
      })
    }
    poll()
    const interval = window.setInterval(poll, 1800)
    return () => { active = false; window.clearInterval(interval) }
  }, [settings?.sync.running])

  useEffect(() => {
    if (!settings?.sync.finished_at || settings.sync.succeeded !== true) return
    void api.overview().then(setOverview).catch((error: unknown) => setApiError(friendlyError(error)))
  }, [settings?.sync.finished_at, settings?.sync.succeeded])

  const openScreen = (next: Screen) => {
    if (next !== 'welcome') localStorage.setItem('prisma-web-welcome-seen', 'true')
    setScreen(next)
  }

  if (screen === 'welcome') {
    return <WelcomeScreen onStart={() => openScreen('home')} onConfigure={() => openScreen('settings')} />
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Brand />
        <div className="workspace-switcher">
          <div className="workspace-avatar">P</div>
          <div className="workspace-copy">
            <strong>Prisma Finanças</strong>
            <span>Espaço pessoal</span>
          </div>
          <ChevronDown size={16} />
        </div>
        <p className="nav-caption">MENU</p>
        <nav className="primary-nav" aria-label="Navegação principal">
          {navigation.map(({ id, label, icon: Icon }) => (
            <button
              className={`nav-link ${screen === id ? 'active' : ''}`}
              key={id}
              onClick={() => openScreen(id)}
              aria-current={screen === id ? 'page' : undefined}
            >
              <Icon size={19} strokeWidth={1.8} />
              <span>{label}</span>
              {id === 'assistant' && <span className="nav-new">IA</span>}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="local-status">
            <span className={`status-dot ${health?.database_ready ? 'online' : ''}`} />
            <span>{health?.database_ready ? 'Seus dados estão locais' : 'Aguardando configuração'}</span>
          </div>
          <button className="nav-link" onClick={() => openScreen('settings')}>
            <CircleHelp size={18} />
            <span>Ajuda e suporte</span>
          </button>
          <div className="profile-row">
            <div className="profile-avatar"><CircleUserRound size={20} /></div>
            <div className="profile-copy"><strong>Minha conta</strong><span>Prisma local</span></div>
            <MoreHorizontal size={19} />
          </div>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="breadcrumb">
            <span>Prisma</span><span className="breadcrumb-separator">/</span>
            <strong>{navigation.find((item) => item.id === screen)?.label ?? 'Início'}</strong>
          </div>
          <div className="topbar-actions">
            <span className="local-badge"><LockKeyhole size={13} /> Local e privado</span>
            <button className="icon-button" aria-label="Atualizar dados" onClick={() => { setLoading(true); void refresh() }}>
              <RefreshCw size={17} className={loading ? 'spin' : ''} />
            </button>
            <div className="topbar-avatar">P</div>
          </div>
        </header>

        <main className="page-content">
          {apiError && (
            <div className="notice notice-error" role="alert">
              <span>{apiError}</span>
              <button onClick={() => void refresh()} aria-label="Tentar novamente"><RefreshCw size={15} /></button>
            </div>
          )}
          {screen === 'home' && <HomeScreen overview={overview} settings={settings} onNavigate={openScreen} onError={setApiError} />}
          {screen === 'transactions' && <TransactionsScreen />}
          {screen === 'summaries' && <SummariesScreen />}
          {screen === 'assistant' && <AssistantScreen assistantConfigured={health?.assistant_configured ?? false} />}
          {screen === 'settings' && (
            <SettingsScreen
              settings={settings}
              health={health}
              onSettings={setSettings}
              onRefresh={refresh}
            />
          )}
        </main>
      </div>
      <nav className="mobile-nav" aria-label="Navegação principal">
        {navigation.map(({ id, label, icon: Icon }) => (
          <button key={id} className={screen === id ? 'active' : ''} onClick={() => openScreen(id)}>
            <Icon size={20} /><span>{label}</span>
          </button>
        ))}
      </nav>
    </div>
  )
}

function Brand() {
  return (
    <div className="brand-lockup">
      <div className="brand-mark"><span /><span /><span /></div>
      <div><strong>prisma</strong><span>finanças pessoais</span></div>
    </div>
  )
}

function WelcomeScreen({ onStart, onConfigure }: { onStart: () => void; onConfigure: () => void }) {
  return (
    <main className="welcome-page">
      <div className="welcome-top"><Brand /><span><LockKeyhole size={14} /> Seus dados ficam na sua máquina</span></div>
      <section className="welcome-card">
        <div className="welcome-art">
          <div className="welcome-orbit orbit-one" /><div className="welcome-orbit orbit-two" />
          <div className="welcome-spark"><Sparkles size={23} /></div>
          <div className="welcome-mini-card mini-card-one"><span>Gastos do mês</span><strong>Visão clara, decisões tranquilas.</strong></div>
          <div className="welcome-mini-card mini-card-two"><span className="welcome-check"><Check size={14} /></span><strong>Seus dados, com você</strong></div>
        </div>
        <div className="welcome-copy">
          <span className="eyebrow"><span className="eyebrow-mark" /> BEM-VINDA(O) AO PRISMA</span>
          <h1>Mais clareza para cuidar do seu dinheiro.</h1>
          <p>Reúna suas contas, acompanhe seus gastos e converse com seu assistente financeiro — com os dados guardados localmente.</p>
          <div className="welcome-points">
            <div><span className="point-icon violet"><Landmark size={17} /></span><span><strong>Tudo em um só lugar</strong><small>Contas, cartões e transações</small></span></div>
            <div><span className="point-icon teal"><ShieldCheck size={17} /></span><span><strong>Privacidade por padrão</strong><small>Seu banco de dados permanece local</small></span></div>
            <div><span className="point-icon coral"><Sparkles size={17} /></span><span><strong>Um assistente que explica</strong><small>Respostas sobre suas finanças</small></span></div>
          </div>
          <button className="button button-primary welcome-cta" onClick={onConfigure}>Configurar minha conexão <ArrowRight size={17} /></button>
          <button className="text-button welcome-skip" onClick={onStart}>Explorar a interface</button>
        </div>
      </section>
      <footer className="welcome-footer"><span>Prisma · Finanças com mais bem-estar</span><span>Feito para ampliar seu potencial.</span></footer>
    </main>
  )
}

function PageHeading({ eyebrow, title, description, actions }: {
  eyebrow?: string
  title: string
  description?: string
  actions?: ReactNode
}) {
  return (
    <div className="page-heading">
      <div>{eyebrow && <span className="eyebrow">{eyebrow}</span>}<h1>{title}</h1>{description && <p>{description}</p>}</div>
      {actions && <div className="heading-actions">{actions}</div>}
    </div>
  )
}

function HomeScreen({ overview, settings, onNavigate, onError }: {
  overview: Overview | null
  settings: LocalSettings | null
  onNavigate: (screen: Screen) => void
  onError: (message: string) => void
}) {
  const [monthlySummary, setMonthlySummary] = useState<Summary | null>(null)
  const [todayLabel] = useState(() =>
    new Intl.DateTimeFormat('pt-BR', { weekday: 'long', day: 'numeric', month: 'long' })
      .format(new Date()).toUpperCase(),
  )
  useEffect(() => {
    void api.summaries(monthStart()).then(setMonthlySummary).catch((cause: unknown) => {
      setMonthlySummary(null)
      onError(friendlyError(cause))
    })
  }, [onError])
  const change = overview?.previousMonthExpense
    ? ((overview.monthExpense - overview.previousMonthExpense) / overview.previousMonthExpense) * 100
    : null
  const accounts = overview?.accounts ?? []
  const bankAccounts = accounts.filter((account) => account.tipo_conta === 'conta')
  const cards = accounts.filter((account) => account.tipo_conta === 'cartao')
  const chartBars = monthlySummary?.evolution ?? []
  const chartMax = Math.max(0, ...chartBars.flatMap((point) => [point.expense, point.income]))
  const chartTicks = [chartMax, chartMax * 0.75, chartMax * 0.5, chartMax * 0.25, 0]
  const compactCurrency = new Intl.NumberFormat('pt-BR', {
    style: 'currency', currency: 'BRL', notation: 'compact', maximumFractionDigits: 0,
  })

  return (
    <>
      <PageHeading
        eyebrow={todayLabel}
        title="Seu dinheiro, em perspectiva."
        description="Acompanhe o que está acontecendo com suas finanças."
        actions={<button className="button button-secondary" onClick={() => onNavigate('transactions')}>Ver transações <ArrowRight size={15} /></button>}
      />
      {(!settings?.credentialsConfigured || !settings.databaseReady) && (
        <div className="setup-callout">
          <div className="setup-icon"><ShieldCheck size={19} /></div>
          <div><strong>Vamos conectar suas finanças</strong><span>Configure suas conexões Pluggy para carregar dados reais nesta visão.</span></div>
          <button className="text-button" onClick={() => onNavigate('settings')}>Configurar <ArrowRight size={15} /></button>
        </div>
      )}
      <section className="dashboard-grid">
        <article className="balance-card">
          <div className="balance-card-top"><span><span className="balance-icon"><Landmark size={16} /></span> Saldo em contas</span><button aria-label="Mais opções"><MoreHorizontal size={19} /></button></div>
          <div className="balance-amount">{moneyOrDash(overview?.bankBalance)}</div>
          <div className="balance-caption">{bankAccounts.length ? `${bankAccounts.length} conta${bankAccounts.length === 1 ? '' : 's'} conectada${bankAccounts.length === 1 ? '' : 's'}` : 'Aguardando conexão bancária'}</div>
          <div className="balance-footer"><span>Gasto neste mês</span><strong>{moneyOrDash(overview?.monthExpense)}</strong></div>
          <div className="balance-card-glow" />
        </article>
        <article className="metric-card">
          <div className="metric-heading"><span className="metric-icon coral-icon"><CreditCard size={17} /></span><span>Faturas em aberto</span><button aria-label="Mais opções"><MoreHorizontal size={18} /></button></div>
          <strong className="metric-value">{moneyOrDash(overview?.cardBills)}</strong>
          <span className="metric-caption">{cards.length ? `${cards.length} cartão${cards.length === 1 ? '' : 'ões'} conectado${cards.length === 1 ? '' : 's'}` : 'Nenhum cartão conectado'}</span>
          <div className="metric-footer"><span>Disponível em cartões</span><strong>{overview ? money(cards.reduce((sum, item) => sum + (item.limite_disponivel ?? 0), 0)) : 'R$ —'}</strong></div>
        </article>
        <article className="metric-card spending-card">
          <div className="metric-heading"><span className="metric-icon teal-icon"><ArrowDownRight size={17} /></span><span>Gastos do mês</span><button aria-label="Mais opções"><MoreHorizontal size={18} /></button></div>
          <strong className="metric-value">{moneyOrDash(overview?.monthExpense)}</strong>
          <span className="metric-caption">Comparado ao mesmo período do mês passado</span>
          <div className="comparison-row">
            {change === null ? <span className="comparison-neutral">Sem comparação disponível</span> : (
              <span className={`change-pill ${change <= 0 ? 'positive' : 'negative'}`}>
                {change <= 0 ? <ArrowDownLeft size={13} /> : <ArrowUpRight size={13} />}
                {Math.abs(change).toFixed(1)}%
              </span>
            )}
            <span className="comparison-caption">vs. mês anterior</span>
          </div>
        </article>
      </section>

      <section className="home-middle-grid">
        <article className="panel trend-panel">
          <div className="panel-header"><div><h2>Panorama financeiro</h2><p>Entradas e saídas nos últimos seis meses</p></div><button className="select-button">Últimos 6 meses <ChevronDown size={14} /></button></div>
          <div className="chart-legend"><span><i className="legend-dot violet-dot" />Gastos</span><span><i className="legend-dot teal-dot" />Entradas</span></div>
          <div className="trend-chart" role="img" aria-label="Movimento financeiro dos últimos seis meses">
            <div className="chart-y-labels">{chartTicks.map((tick, index) => <span key={index}>{compactCurrency.format(tick)}</span>)}</div>
            <div className="chart-plot">
              <div className="chart-grid-lines"><i /><i /><i /><i /><i /></div>
              <div className="home-chart-bars">
                {chartBars.map((point) => (
                  <div className="home-chart-group" key={point.month} title={`${monthLabel(point.month)} · gastos ${money(point.expense)} · entradas ${money(point.income)}`}>
                    <i style={{ height: `${chartMax ? (point.expense / chartMax) * 100 : 0}%` }} />
                    <i className="income-bar" style={{ height: `${chartMax ? (point.income / chartMax) * 100 : 0}%` }} />
                  </div>
                ))}
              </div>
              <div className="chart-months">{chartBars.map((bar) => <span key={bar.month}>{new Intl.DateTimeFormat('pt-BR', { month: 'short' }).format(new Date(Number(bar.month.slice(0, 4)), Number(bar.month.slice(5)) - 1, 1))}</span>)}</div>
            </div>
          </div>
          <p className="chart-footnote"><span className="chart-info">i</span> {chartMax ? 'Valores calculados a partir das movimentações sincronizadas.' : 'Conecte sua conta para ver seus dados reais neste gráfico.'}</p>
        </article>
        <article className="panel accounts-panel">
          <div className="panel-header"><div><h2>Contas e cartões</h2><p>Suas conexões financeiras</p></div><button className="more-button" onClick={() => onNavigate('settings')} aria-label="Gerenciar conexões"><MoreHorizontal size={19} /></button></div>
          <div className="account-list">
            {accounts.length === 0 ? <EmptyInline icon={<Landmark size={19} />} text="Suas contas conectadas aparecerão aqui." /> :
              accounts.slice(0, 5).map((account, index) => (
                <div className="account-row" key={`${account.conta}-${index}`}>
                  <div className={`bank-logo bank-${index % 4}`}>{account.tipo_conta === 'cartao' ? <CreditCard size={17} /> : <Landmark size={17} />}</div>
                  <div className="account-name"><strong>{account.conta}</strong><span>{account.banco ?? 'Instituição financeira'}</span></div>
                  <div className="account-value"><strong>{money(account.tipo_conta === 'cartao' ? account.fatura_aberta ?? account.fatura_fechada : account.saldo)}</strong><span>{account.tipo_conta === 'cartao' ? 'Fatura' : 'Saldo'}</span></div>
                </div>
              ))}
          </div>
          <button className="panel-link" onClick={() => onNavigate('settings')}>Gerenciar conexões <ArrowRight size={14} /></button>
        </article>
      </section>

      <section className="panel recent-panel">
        <div className="panel-header"><div><h2>Transações recentes</h2><p>Um olhar rápido sobre suas movimentações</p></div><button className="text-button" onClick={() => onNavigate('transactions')}>Ver todas <ArrowRight size={14} /></button></div>
        <TransactionList items={overview?.recentTransactions ?? []} compact />
      </section>
      <div className="page-footer"><span>Última sincronização: {overview?.lastSync ? fullDate.format(new Date(overview.lastSync)) : 'ainda não sincronizado'}</span><button onClick={() => onNavigate('settings')}><RefreshCw size={13} /> Atualizar agora</button></div>
    </>
  )
}

function TransactionsScreen() {
  const [query, setQuery] = useState('')
  const [period, setPeriod] = useState('all')
  const [account, setAccount] = useState('')
  const [category, setCategory] = useState('')
  const [result, setResult] = useState<TransactionsResult | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [offset, setOffset] = useState(0)
  const [reloadToken, setReloadToken] = useState(0)
  const [selected, setSelected] = useState<Transaction | null>(null)

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({ query, period, limit: '50', offset: String(offset) })
      if (account) params.set('account', account)
      if (category) params.set('category', category)
      setLoading(true)
      void api.transactions(params)
        .then((data) => { setResult(data); setError('') })
        .catch((cause: unknown) => setError(friendlyError(cause)))
        .finally(() => setLoading(false))
    }, 200)
    return () => window.clearTimeout(timer)
  }, [query, period, account, category, offset, reloadToken])

  const clearFilters = () => { setQuery(''); setPeriod('all'); setAccount(''); setCategory(''); setOffset(0) }
  const hasFilters = Boolean(query || account || category || period !== 'all')

  return (
    <>
      <PageHeading eyebrow="MOVIMENTAÇÕES" title="Transações" description="Acompanhe suas entradas e gastos em um só lugar." actions={<button className="button button-secondary" onClick={() => window.print()}><ArrowDownRight size={15} /> Exportar / imprimir</button>} />
      <div className="transaction-stats">
        <div><span>Total de transações</span><strong>{result?.total ?? '—'}</strong></div>
        <div><span>Gastos no período</span><strong className="stat-expense">{money(result?.expense)}</strong></div>
        <div><span>Entradas no período</span><strong className="stat-income">{money(result?.income)}</strong></div>
      </div>
      <section className="panel transaction-panel">
        <div className="filter-toolbar">
          <label className="search-field"><Search size={17} /><input value={query} onChange={(event) => { setQuery(event.target.value); setOffset(0) }} placeholder="Buscar por descrição ou estabelecimento" /><kbd>⌘ K</kbd></label>
          <div className="filter-selects">
            <select aria-label="Filtrar por período" value={period} onChange={(event) => { setPeriod(event.target.value); setOffset(0) }}>
              <option value="all">Todo o período</option><option value="month">Este mês</option><option value="last-month">Mês passado</option><option value="three-months">Últimos 3 meses</option><option value="year">Este ano</option>
            </select>
            <select aria-label="Filtrar por conta" value={account} onChange={(event) => { setAccount(event.target.value); setOffset(0) }}>
              <option value="">Todas as contas</option>{result?.accounts.map((name) => <option key={name}>{name}</option>)}
            </select>
            <select aria-label="Filtrar por categoria" value={category} onChange={(event) => { setCategory(event.target.value); setOffset(0) }}>
              <option value="">Todas as categorias</option>{result?.categories.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </div>
        </div>
        {error && <InlineError message={error} />}
        {loading ? <LoadingState label="Carregando transações…" /> : result?.items.length ? (
          <>
            <TransactionList items={result.items} onSelect={setSelected} />
            <div className="pagination">
              <span>Exibindo {offset + 1}–{Math.min(offset + result.items.length, result.total)} de {result.total}</span>
              <div><button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))} aria-label="Página anterior"><ChevronLeft size={17} /></button><button disabled={offset + 50 >= result.total} onClick={() => setOffset(offset + 50)} aria-label="Próxima página"><ChevronRight size={17} /></button></div>
            </div>
          </>
        ) : <EmptyState title={hasFilters ? 'Nada encontrado' : 'Sem transações por enquanto'} body={hasFilters ? 'Tente ajustar sua busca ou seus filtros.' : 'Conecte uma instituição para carregar suas movimentações.'} action={hasFilters ? <button className="text-button" onClick={clearFilters}>Limpar filtros</button> : undefined} />}
      </section>
      {selected && (
        <TransactionDetailDialog
          transaction={selected}
          onClose={() => setSelected(null)}
          onSaved={() => { setSelected(null); setReloadToken((current) => current + 1) }}
        />
      )}
    </>
  )
}

function SummariesScreen() {
  const [month, setMonth] = useState(monthStart)
  const [summary, setSummary] = useState<Summary | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    void api.summaries(month).then((data) => { setSummary(data); setError('') })
      .catch((cause: unknown) => setError(friendlyError(cause))).finally(() => setLoading(false))
  }, [month])
  const goMonth = (step: number) => {
    const [year, monthNumber] = month.split('-').map(Number)
    const date = new Date(year, monthNumber - 1 + step, 1)
    const next = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`
    if (next <= monthStart()) {
      setLoading(true)
      setMonth(next)
    }
  }
  const maxBar = Math.max(1, ...(summary?.evolution.map((point) => point.expense) ?? []))
  return (
    <>
      <PageHeading eyebrow="SEU MÊS EM FOCO" title="Resumos" description="Entenda seus hábitos e acompanhe sua evolução." actions={<div className="month-picker"><button onClick={() => goMonth(-1)} aria-label="Mês anterior"><ChevronLeft size={17} /></button><strong>{monthLabel(month)}</strong><button onClick={() => goMonth(1)} disabled={month >= monthStart()} aria-label="Próximo mês"><ChevronRight size={17} /></button></div>} />
      {error && <InlineError message={error} />}
      {loading ? <LoadingState label="Calculando seus resumos…" /> : summary && !summary.hasTransactions ? <EmptyState title="Resumos a caminho" body="Quando houver movimentações neste período, seus totais e tendências aparecerão aqui." /> : summary && (
        <>
          <section className="summary-total-grid">
            <SummaryMetric label="Total de gastos" value={money(summary.expense)} icon={<ArrowUpRight size={17} />} tone="coral" />
            <SummaryMetric label="Total de entradas" value={money(summary.income)} icon={<ArrowDownLeft size={17} />} tone="teal" />
            <SummaryMetric label="Saldo do período" value={money(summary.net)} icon={<Banknote size={17} />} tone="violet" />
          </section>
          <section className="summary-grid">
            <article className="panel summary-chart-panel">
              <div className="panel-header"><div><h2>Evolução dos gastos</h2><p>Últimos seis meses</p></div><span className="chart-legend"><i className="legend-dot violet-dot" />Gastos</span></div>
              <div className="bars-chart">
                {summary.evolution.map((point) => (
                  <div className="bar-column" key={point.month} title={`${monthLabel(point.month)}: ${money(point.expense)}`}>
                    <span className="bar-value">{point.expense ? money(point.expense) : '—'}</span>
                    <div className="bar-track"><i style={{ height: `${Math.max(point.expense ? 5 : 0, (point.expense / maxBar) * 100)}%` }} /></div>
                    <span className="bar-label">{new Intl.DateTimeFormat('pt-BR', { month: 'short' }).format(new Date(Number(point.month.slice(0, 4)), Number(point.month.slice(5)) - 1, 1))}</span>
                  </div>
                ))}
              </div>
            </article>
            <article className="panel category-panel">
              <div className="panel-header"><div><h2>Gastos por categoria</h2><p>Distribuição no período</p></div><PieChart size={18} className="panel-muted-icon" /></div>
              {summary.categories.length ? <div className="category-list">{summary.categories.slice(0, 7).map((item, index) => (
                <div className="category-row" key={item.name}>
                  <div className="category-label"><span className={`category-swatch swatch-${index % 5}`} /><strong>{item.name}</strong><span>{Math.round(item.share * 100)}%</span></div>
                  <div className="category-track"><i className={`swatch-fill-${index % 5}`} style={{ width: `${Math.max(3, item.share * 100)}%` }} /></div>
                  <strong className="category-amount">{money(item.amount)}</strong>
                </div>
              ))}</div> : <EmptyInline icon={<PieChart size={18} />} text="Não há gastos categorizados neste mês." />}
            </article>
          </section>
          <section className="summary-grid lower-summary-grid">
            <article className="panel">
              <div className="panel-header"><div><h2>Maiores gastos</h2><p>Suas cinco maiores movimentações</p></div><ArrowUpRight size={17} className="panel-muted-icon" /></div>
              <TransactionList items={summary.topExpenses} compact />
              {!summary.topExpenses.length && <EmptyInline icon={<Banknote size={18} />} text="Nenhum gasto neste período." />}
            </article>
            <article className="panel">
              <div className="panel-header"><div><h2>Recorrentes e assinaturas</h2><p>Valores consistentes nos últimos meses</p></div><RefreshCw size={16} className="panel-muted-icon" /></div>
              {summary.recurring.length ? <div className="recurring-list">{summary.recurring.map((item) => (
                <div className="recurring-row" key={`${item.name}-${item.lastDate}`}><div className="recurring-mark"><RefreshCw size={15} /></div><div className="recurring-copy"><strong>{item.name}</strong><span>{item.category} · {item.monthsCount} meses</span></div><div className="recurring-value"><strong>{money(item.amount)}</strong><span>por mês</span></div></div>
              ))}</div> : <EmptyInline icon={<RefreshCw size={18} />} text="Ainda não identificamos cobranças recorrentes." />}
            </article>
          </section>
        </>
      )}
    </>
  )
}

function SummaryMetric({ label, value, icon, tone }: { label: string; value: string; icon: ReactNode; tone: string }) {
  return <article className="summary-metric panel"><span className={`metric-icon ${tone}-icon`}>{icon}</span><span>{label}</span><strong>{value}</strong></article>
}

interface ChatEntry {
  role: 'user' | 'assistant'
  text: string
  metadata?: string
}

function AssistantScreen({ assistantConfigured }: { assistantConfigured: boolean }) {
  const [messages, setMessages] = useState<ChatEntry[]>([])
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [conversationId] = useState(() => crypto.randomUUID())
  const suggestions = ['Quanto gastei neste mês?', 'Quais foram minhas maiores compras?', 'Como posso organizar meu orçamento?']

  const send = async (value: string) => {
    const question = value.trim()
    if (!question || busy) return
    setMessage('')
    setError('')
    setMessages((current) => [...current, { role: 'user', text: question }])
    setBusy(true)
    try {
      const answer = await api.chat(question, conversationId)
      setMessages((current) => [...current, {
        role: 'assistant',
        text: answer.resposta ?? answer.erro ?? 'Não foi possível responder agora.',
        metadata: answer.destinos?.length ? `Respondido com ${answer.destinos.join(', ')}` : undefined,
      }])
    } catch (cause) {
      setError(friendlyError(cause))
      setMessages((current) => [...current, { role: 'assistant', text: friendlyError(cause) }])
    } finally {
      setBusy(false)
    }
  }

  const submit = (event: FormEvent) => { event.preventDefault(); void send(message) }

  return (
    <>
      <PageHeading eyebrow="CONVERSA COM O PRISMA" title="Assistente" description="Pergunte sobre suas finanças em linguagem natural." actions={<span className="assistant-live"><i /> Assistente local</span>} />
      <section className="assistant-layout">
        <div className="assistant-main panel">
          <div className="assistant-heading"><div className="assistant-avatar"><Sparkles size={19} /></div><div><strong>Seu assistente financeiro</strong><span><i /> Disponível para ajudar</span></div><button className="more-button" aria-label="Opções da conversa"><MoreHorizontal size={19} /></button></div>
          <div className="chat-scroll">
            {messages.length === 0 ? (
              <div className="chat-welcome">
                <div className="chat-orb"><Sparkles size={24} /></div>
                <h2>Olá! Como posso ajudar?</h2>
                <p>Posso responder dúvidas sobre seus gastos ou explicar conceitos de educação financeira.</p>
                <div className="suggestion-list">{suggestions.map((item) => <button key={item} onClick={() => void send(item)}>{item}<ArrowUpRight size={14} /></button>)}</div>
              </div>
            ) : messages.map((entry, index) => (
              <div className={`chat-message ${entry.role}`} key={`${entry.role}-${index}`}>
                {entry.role === 'assistant' && <div className="message-avatar"><Sparkles size={14} /></div>}
                <div className="message-content"><p>{entry.text}</p>{entry.metadata && <span>{entry.metadata}</span>}</div>
                {entry.role === 'user' && <div className="message-user-avatar">P</div>}
              </div>
            ))}
            {busy && <div className="chat-message assistant"><div className="message-avatar"><Sparkles size={14} /></div><div className="message-content typing"><i /><i /><i /></div></div>}
            <div id="chat-bottom" />
          </div>
          {error && <InlineError message={error} />}
          <form className="chat-composer" onSubmit={submit}>
            <textarea value={message} onChange={(event) => setMessage(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void send(message) } }} placeholder="Escreva sua pergunta..." rows={1} maxLength={1000} aria-label="Mensagem para o assistente" />
            <div className="composer-footer"><span>Respostas podem conter imprecisões. Confira informações importantes.</span><button type="submit" className="send-button" disabled={!message.trim() || busy} aria-label="Enviar mensagem">{busy ? <LoaderCircle size={17} className="spin" /> : <Send size={16} />}</button></div>
          </form>
        </div>
        <aside className="assistant-side">
          <div className="assistant-tip"><div className="tip-icon"><MessageCircle size={18} /></div><h3>Sobre o assistente</h3><p>O Prisma encaminha perguntas aos agentes locais, que consultam os dados disponíveis e explicam conceitos financeiros.</p><div className="tip-divider" /><div className="tip-security"><LockKeyhole size={15} /><span>As conversas passam pelo serviço local. Perguntas podem ser enviadas ao modelo configurado.</span></div></div>
          <div className="privacy-card"><ShieldCheck size={17} /><div><strong>Seus dados ficam no seu computador</strong><span>Esta interface só funciona com os serviços locais ativos.</span></div></div>
          {!assistantConfigured && <div className="notice notice-warn"><CircleHelp size={16} /><span>Configure a chave do modelo no `.env` local para habilitar respostas com IA.</span></div>}
        </aside>
      </section>
    </>
  )
}

function SettingsScreen({ settings, health, onSettings, onRefresh }: {
  settings: LocalSettings | null
  health: Health | null
  onSettings: (value: LocalSettings) => void
  onRefresh: () => Promise<void>
}) {
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [itemIds, setItemIds] = useState('')
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [showGuide, setShowGuide] = useState(false)
  const sync = async () => {
    setNotice('')
    setError('')
    try {
      const syncState = await api.startSync()
      if (settings) onSettings({ ...settings, sync: syncState })
    } catch (cause) { setError(friendlyError(cause)) }
  }
  const save = async (event: FormEvent) => {
    event.preventDefault()
    const ids = itemIds.split(/[\s,;]+/).map((item) => item.trim()).filter(Boolean)
    if (ids.length > 5) {
      setError('O app aceita até cinco conexões Pluggy.')
      return
    }
    setSaving(true)
    setNotice('')
    setError('')
    try {
      const result = await api.saveCredentials(clientId, clientSecret, ids)
      setNotice(result.message)
      setClientId('')
      setClientSecret('')
      setItemIds('')
      await onRefresh()
    } catch (cause) { setError(friendlyError(cause)) }
    finally { setSaving(false) }
  }
  const removeSecrets = () => { setClientId(''); setClientSecret('') }

  return (
    <>
      <PageHeading eyebrow="PREFERÊNCIAS" title="Ajustes" description="Gerencie conexões e o funcionamento local do Prisma." />
      <div className="settings-layout">
        <section className="settings-main">
          <article className="panel settings-section">
            <div className="settings-section-heading"><div className="settings-large-icon"><Landmark size={19} /></div><div><h2>Conexões financeiras</h2><p>Credenciais armazenadas somente neste computador.</p></div><span className={`connection-pill ${settings?.credentialsConfigured ? 'connected' : ''}`}><i />{settings?.credentialsConfigured ? 'Configurado' : 'Não configurado'}</span></div>
            <div className="connection-summary">
              <div className="connection-emblem"><Landmark size={20} /></div>
              <div><strong>Pluggy · Open Finance</strong><span>{settings?.connectionCount ? `${settings.connectionCount} conexão${settings.connectionCount === 1 ? '' : 'ões'} no banco local` : 'Conecte suas contas e cartões'}</span></div>
              {settings?.credentialsConfigured && <ShieldCheck size={17} className="connected-check" />}
            </div>
            <form className="credentials-form" onSubmit={save} autoComplete="off">
              <div className="form-grid">
                <label>Client ID<input value={clientId} onChange={(event) => setClientId(event.target.value)} placeholder={settings?.credentialsConfigured ? 'Configurado — informe para substituir' : 'Seu Client ID da Pluggy'} autoComplete="off" /></label>
                <label>Client Secret<input type="password" value={clientSecret} onChange={(event) => setClientSecret(event.target.value)} placeholder="••••••••••••••••" autoComplete="new-password" /></label>
              </div>
              <label>Item IDs das conexões<input value={itemIds} onChange={(event) => setItemIds(event.target.value)} placeholder="IDs separados por vírgula" autoComplete="off" /></label>
              <p className="form-hint"><LockKeyhole size={13} /> As credenciais são testadas antes de salvar e ficam em um arquivo local protegido.</p>
              {notice && <div className="notice notice-success"><Check size={15} />{notice}</div>}
              {error && <InlineError message={error} />}
              <div className="form-actions"><button type="button" className="text-button" onClick={removeSecrets}>Limpar campos</button><button className="button button-primary" type="submit" disabled={saving || !clientId.trim() || !clientSecret.trim() || !itemIds.trim()}>{saving ? <><LoaderCircle size={15} className="spin" /> Testando…</> : <><ShieldCheck size={15} /> Testar e salvar</>}</button></div>
            </form>
          </article>

          <article className="panel settings-section">
            <div className="settings-section-heading"><div className="settings-large-icon teal-settings"><RefreshCw size={18} /></div><div><h2>Sincronização de dados</h2><p>Atualize contas, cartões e transações da Pluggy.</p></div></div>
            <div className="sync-status-card">
              <span className={`sync-status-icon ${settings?.sync.running ? 'is-running' : settings?.sync.succeeded ? 'is-done' : ''}`}>{settings?.sync.running ? <LoaderCircle size={17} className="spin" /> : settings?.sync.succeeded ? <Check size={17} /> : <RefreshCw size={17} />}</span>
              <div><strong>{settings?.sync.running ? 'Sincronização em andamento' : settings?.sync.message ?? 'Pronto para sincronizar'}</strong><span>{settings?.lastSync ? `Última atualização: ${fullDate.format(new Date(settings.lastSync))}` : 'Seus dados ainda não foram carregados.'}</span></div>
              <button className="button button-secondary" onClick={() => void sync()} disabled={!settings?.credentialsConfigured || settings.sync.running}><RefreshCw size={14} className={settings?.sync.running ? 'spin' : ''} /> Sincronizar agora</button>
            </div>
            <p className="sync-footnote">A sincronização acessa a Pluggy pela máquina local e atualiza o banco compartilhado dos agentes.</p>
          </article>

          <article className="panel settings-section">
            <div className="settings-section-heading"><div className="settings-large-icon coral-settings"><Bot size={18} /></div><div><h2>Assistente financeiro</h2><p>Conexão com o orquestrador e os modelos locais.</p></div></div>
            <div className="status-rows">
              <StatusRow label="API Web local" value="Ativa" ok />
              <StatusRow label="Banco de dados" value={health?.database_ready ? 'Disponível' : 'Aguardando configuração'} ok={health?.database_ready ?? false} />
              <StatusRow label="Chave do modelo" value={health?.assistant_configured ? 'Configurada' : 'Não configurada'} ok={health?.assistant_configured ?? false} />
              <StatusRow label="Endereço" value="127.0.0.1 · somente este computador" ok />
            </div>
          </article>
        </section>
        <aside className="settings-aside">
          <div className="privacy-card prominent"><div className="privacy-shield"><ShieldCheck size={20} /></div><strong>Privacidade por padrão</strong><p>A interface Web é servida localmente. Suas credenciais não são devolvidas ao navegador.</p><div className="privacy-check"><Check size={14} /> API vinculada apenas a 127.0.0.1</div><div className="privacy-check"><Check size={14} /> Banco de dados em modo somente leitura</div><div className="privacy-check"><Check size={14} /> Credenciais Pluggy com permissão restrita</div></div>
          <div className="help-card"><CircleHelp size={17} /><div><strong>Precisa de ajuda?</strong><span>Veja onde encontrar o Client ID, o segredo e os IDs das conexões.</span><button className="text-button" onClick={() => setShowGuide(true)}>Como conectar <ArrowRight size={13} /></button></div></div>
        </aside>
      </div>
      {showGuide && <ConnectionGuideDialog onClose={() => setShowGuide(false)} />}
    </>
  )
}

function ConnectionGuideDialog({ onClose }: { onClose: () => void }) {
  const steps = [
    ['Crie sua conta no Meu Pluggy', 'Acesse meu.pluggy.ai e conecte seus bancos.'],
    ['Crie uma conta no Dashboard', 'Acesse dashboard.pluggy.ai; o painel de desenvolvedor é gratuito para uso pessoal.'],
    ['Crie uma aplicação', 'Adicione o conector MeuPluggy e crie uma aplicação de desenvolvimento para obter Client ID e Client Secret.'],
    ['Autorize seus bancos', 'Na aplicação Demo, autorize cada conexão da sua conta Meu Pluggy.'],
    ['Copie os itemIds', 'Em Connected Items, copie o ID de cada conexão (até cinco).'],
  ]
  return (
    <div className="dialog-scrim" role="presentation" onClick={onClose}>
      <section className="transaction-dialog connection-guide-dialog panel" role="dialog" aria-modal="true" aria-labelledby="guide-title" onClick={(event) => event.stopPropagation()}>
        <div className="dialog-heading"><div className="settings-large-icon"><Landmark size={18} /></div><div><h2 id="guide-title">Como conectar suas contas</h2><span>Você vai precisar do Client ID, Client Secret e dos itemIds.</span></div><button className="icon-button" onClick={onClose} aria-label="Fechar guia"><X size={17} /></button></div>
        <div className="connection-guide-steps">{steps.map(([title, detail], index) => <div className="guide-step" key={title}><span>{index + 1}</span><div><strong>{title}</strong><p>{detail}</p></div></div>)}</div>
        <div className="guide-links"><a href="https://meu.pluggy.ai" target="_blank" rel="noreferrer">Abrir Meu Pluggy <ArrowUpRight size={14} /></a><a href="https://dashboard.pluggy.ai" target="_blank" rel="noreferrer">Abrir Dashboard <ArrowUpRight size={14} /></a></div>
        <div className="guide-note"><CircleHelp size={15} /><span>O Meu Pluggy atualiza os dados bancários uma vez ao dia; compras recentes podem aparecer no dia seguinte.</span></div>
        <button className="button button-primary guide-close" onClick={onClose}>Entendi</button>
      </section>
    </div>
  )
}

function StatusRow({ label, value, ok }: { label: string; value: string; ok: boolean }) {
  return <div className="status-row"><span>{label}</span><strong><i className={`status-dot ${ok ? 'online' : ''}`} />{value}</strong></div>
}

function TransactionList({ items, compact = false, onSelect }: {
  items: Transaction[]
  compact?: boolean
  onSelect?: (transaction: Transaction) => void
}) {
  if (!items.length) return <EmptyInline icon={<WalletCards size={18} />} text="Nenhuma movimentação para mostrar." />
  return (
    <div className={`transaction-list ${compact ? 'compact' : ''}`}>
      {!compact && <div className="transaction-table-head"><span>Descrição</span><span>Categoria</span><span>Conta</span><span>Data</span><span>Valor</span></div>}
      {items.map((item) => (
        <div
          className="transaction-row"
          key={item.id}
          role={onSelect ? 'button' : undefined}
          tabIndex={onSelect ? 0 : undefined}
          onClick={onSelect ? () => onSelect(item) : undefined}
          onKeyDown={onSelect ? (event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              onSelect(item)
            }
          } : undefined}
        >
          <div className="transaction-description">
            <div className={`transaction-icon ${item.income > 0 ? 'income' : ''}`}>{item.income > 0 ? <ArrowDownLeft size={16} /> : <ArrowUpRight size={16} />}</div>
            <div><strong>{item.merchant || item.description}</strong><span>{compact ? item.category : item.description}{item.pending && <em className="pending-pill">Pendente</em>}</span></div>
          </div>
          {!compact && <div className="transaction-cell"><span className="category-pill">{item.category}</span></div>}
          {!compact && <div className="transaction-cell account-cell">{item.account || '—'}{item.bank && <small>{item.bank}</small>}</div>}
          {!compact && <div className="transaction-cell date-cell">{transactionDate(item.date)}</div>}
          <div className={`transaction-amount ${item.income > 0 ? 'income' : ''}`}><strong>{item.income > 0 ? '+' : '−'}{money(item.income > 0 ? item.income : item.expense || Math.abs(item.amount))}</strong><span>{transactionDate(item.date)}{compact ? ` · ${item.account ?? item.bank ?? ''}` : ''}</span></div>
        </div>
      ))}
    </div>
  )
}

function TransactionDetailDialog({ transaction, onClose, onSaved }: {
  transaction: Transaction
  onClose: () => void
  onSaved: () => void
}) {
  const [categories, setCategories] = useState<Category[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  useEffect(() => {
    void api.categories().then(setCategories).catch((cause: unknown) => setError(friendlyError(cause)))
      .finally(() => setLoading(false))
  }, [])
  const selectCategory = async (categoryId: string | null) => {
    setSaving(true)
    setError('')
    try {
      const result = await api.updateCategory(transaction.id, categoryId)
      setNotice(result.message)
      onSaved()
    } catch (cause) {
      setError(friendlyError(cause))
      setSaving(false)
    }
  }
  const formattedAmount = money(Math.abs(transaction.amount))
  const amountPrefix = transaction.income > 0 ? '+' : '−'

  return (
    <div className="dialog-scrim" role="presentation" onClick={onClose}>
      <section className="transaction-dialog panel" role="dialog" aria-modal="true" aria-labelledby="transaction-dialog-title" onClick={(event) => event.stopPropagation()}>
        <div className="dialog-heading">
          <div className="transaction-icon"><WalletCards size={16} /></div>
          <div><h2 id="transaction-dialog-title">{transaction.merchant || transaction.description}</h2><span>{transaction.description}</span></div>
          <button className="icon-button" onClick={onClose} aria-label="Fechar detalhes"><X size={17} /></button>
        </div>
        <div className={`dialog-amount ${transaction.income > 0 ? 'income' : ''}`}>{amountPrefix}{formattedAmount}</div>
        <div className="detail-grid">
          <DetailItem label="Data" value={fullDate.format(new Date(`${transaction.date}T12:00:00`))} />
          <DetailItem label="Conta" value={transaction.account || '—'} />
          <DetailItem label="Instituição" value={transaction.bank || '—'} />
          <DetailItem label="Situação" value={transaction.pending ? 'Pendente' : 'Confirmada'} />
          {transaction.totalInstallments && transaction.totalInstallments > 1 && (
            <DetailItem label="Parcela" value={`${transaction.installment ?? '—'} de ${transaction.totalInstallments}`} />
          )}
        </div>
        <div className="category-editor-heading">
          <div><h3>Categoria</h3><span>{transaction.categoryManual ? 'Escolhida por você' : transaction.categoryId ? 'Categoria da Pluggy' : 'Sem categoria informada'}</span></div>
          {transaction.categoryManual && <button className="text-button" disabled={saving} onClick={() => void selectCategory(null)}>Usar a da Pluggy</button>}
        </div>
        {error && <InlineError message={error} />}
        {notice && <div className="notice notice-success"><Check size={14} />{notice}</div>}
        {loading ? <LoadingState label="Carregando categorias…" /> : (
          <div className="category-picker-list">
            {categories.map((item) => (
              <button
                type="button"
                key={item.id}
                className={`category-picker-row ${item.id === transaction.categoryId ? 'selected' : ''} ${item.level > 1 ? 'sub-category' : ''}`}
                style={{ paddingLeft: item.level > 1 ? 31 : 12 }}
                disabled={saving || item.id === transaction.categoryId}
                onClick={() => void selectCategory(item.id)}
              >
                <span className="category-picker-dot" />
                <span>{item.name}</span>
                {item.id === transaction.categoryId && <Check size={15} />}
              </button>
            ))}
            {!categories.length && <EmptyInline icon={<PieChart size={17} />} text="Nenhuma categoria disponível." />}
          </div>
        )}
      </section>
    </div>
  )
}

function DetailItem({ label, value }: { label: string; value: string }) {
  return <div className="detail-item"><span>{label}</span><strong>{value}</strong></div>
}

function EmptyInline({ icon, text }: { icon: ReactNode; text: string }) {
  return <div className="empty-inline"><span>{icon}</span><p>{text}</p></div>
}

function EmptyState({ title, body, action }: { title: string; body: string; action?: ReactNode }) {
  return <div className="empty-state"><div className="empty-state-icon"><WalletCards size={22} /></div><h3>{title}</h3><p>{body}</p>{action}</div>
}

function LoadingState({ label }: { label: string }) {
  return <div className="loading-state"><LoaderCircle size={19} className="spin" />{label}</div>
}

function InlineError({ message }: { message: string }) {
  return <div className="notice notice-error" role="alert"><X size={15} />{message}</div>
}

export default App
