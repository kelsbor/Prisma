export interface Health {
  status: string
  database_ready: boolean
  credentials_configured: boolean
  assistant_configured: boolean
}

export interface Transaction {
  id: string
  date: string
  description: string
  merchant: string | null
  amount: number
  expense: number
  income: number
  categoryId: string | null
  category: string
  categoryManual: boolean
  categorySource: 'manual' | 'pluggy' | 'default'
  account: string | null
  bank: string | null
  pending: boolean
  installment: number | null
  totalInstallments: number | null
}

export interface Overview {
  today: string
  bankBalance: number
  cardBills: number | null
  monthExpense: number
  previousMonthExpense: number
  accounts: Array<{
    conta: string
    banco: string | null
    tipo_conta: string
    saldo: number | null
    fatura_aberta: number | null
    fatura_fechada: number | null
    vencimento_fatura_fechada: string | null
    limite_disponivel: number | null
    limite_total: number | null
    pagamento_minimo: number | null
    situacao_fatura_fechada: string | null
  }>
  recentTransactions: Transaction[]
  lastSync: string | null
}

export interface TransactionsResult {
  items: Transaction[]
  total: number
  expense: number
  income: number
  accounts: string[]
  categories: Array<{ id: string; name: string }>
  limit: number
  offset: number
}

export interface Summary {
  month: string
  expense: number
  income: number
  net: number
  categories: Array<{ name: string; amount: number; share: number }>
  evolution: Array<{ month: string; expense: number; income: number }>
  topExpenses: Transaction[]
  recurring: Array<{
    name: string
    amount: number
    monthsCount: number
    lastDate: string
    category: string
  }>
  hasTransactions: boolean
}

export interface LocalSettings {
  credentialsConfigured: boolean
  connectionCount: number
  databaseReady: boolean
  lastSync: string | null
  syncSupported: boolean
  syncDisabledReason: string | null
  sync: {
    running: boolean
    succeeded: boolean | null
    message: string
    started_at: string | null
    finished_at: string | null
  }
}

export interface Category {
  id: string
  name: string
  parentId: string | null
  level: number
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...init?.headers,
    },
  })
  const result = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(typeof result.detail === 'string' ? result.detail : 'Não foi possível concluir a operação.')
  }
  return result as T
}

export const api = {
  health: () => request<Health>('/api/health'),
  overview: () => request<Overview>('/api/overview'),
  transactions: (params: URLSearchParams) => request<TransactionsResult>(`/api/transactions?${params}`),
  categories: () => request<Category[]>('/api/categories'),
  updateCategory: (transactionId: string, categoryId: string | null) =>
    request<{ message: string }>(`/api/transactions/${encodeURIComponent(transactionId)}/category`, {
      method: 'PUT',
      body: JSON.stringify({ category_id: categoryId }),
    }),
  summaries: (month: string) => request<Summary>(`/api/summaries?month=${encodeURIComponent(month)}`),
  settings: () => request<LocalSettings>('/api/settings'),
  saveCredentials: (clientId: string, clientSecret: string, itemIds: string[]) =>
    request<{ message: string }>('/api/settings/credentials', {
      method: 'PUT',
      body: JSON.stringify({ client_id: clientId, client_secret: clientSecret, item_ids: itemIds }),
    }),
  startSync: () => request<LocalSettings['sync']>('/api/sync', { method: 'POST' }),
  chat: (mensagem: string, conversaId: string) =>
    request<{ resposta?: string; erro?: string; rota?: string; destinos?: string[]; agentes?: unknown }>(
      '/api/assistant/chat',
      { method: 'POST', body: JSON.stringify({ mensagem, conversa_id: conversaId }) },
    ),
}
