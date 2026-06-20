import axios from 'axios'
import type { TripFormData, TripPlanResponse, TripHistoryItem, FeedbackRequest } from '@/types'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 120000, // 2分钟超时
  headers: {
    'Content-Type': 'application/json'
  }
})

// 请求拦截器
apiClient.interceptors.request.use(
  (config) => {
    console.log('发送请求:', config.method?.toUpperCase(), config.url)
    return config
  },
  (error) => {
    console.error('请求错误:', error)
    return Promise.reject(error)
  }
)

// 响应拦截器
apiClient.interceptors.response.use(
  (response) => {
    console.log('收到响应:', response.status, response.config.url)
    return response
  },
  (error) => {
    console.error('响应错误:', error.response?.status, error.message)
    return Promise.reject(error)
  }
)

/**
 * 生成旅行计划
 */
export async function generateTripPlan(formData: TripFormData): Promise<TripPlanResponse> {
  try {
    const response = await apiClient.post<TripPlanResponse>('/api/trip/plan', formData)
    return response.data
  } catch (error: any) {
    console.error('生成旅行计划失败:', error)
    throw new Error(error.response?.data?.detail || error.message || '生成旅行计划失败')
  }
}

/**
 * 健康检查
 */
export async function healthCheck(): Promise<any> {
  try {
    const response = await apiClient.get('/health')
    return response.data
  } catch (error: any) {
    console.error('健康检查失败:', error)
    throw new Error(error.message || '健康检查失败')
  }
}

/**
 * 获取旅行历史记录
 */
export async function getTripHistory(city?: string, status?: string): Promise<{ success: boolean; data: TripHistoryItem[] }> {
  const params = new URLSearchParams()
  if (city) params.append('city', city)
  if (status) params.append('status', status)
  const response = await apiClient.get(`/api/trip/history?${params.toString()}`)
  return response.data
}

/**
 * 提交评价反馈
 */
export async function submitFeedback(data: FeedbackRequest): Promise<{ success: boolean; message: string; updated_count: number }> {
  const response = await apiClient.post('/api/trip/feedback', data)
  return response.data
}

/** 获取规划质量统计 */
export async function getTripStats(): Promise<PlanStatsResponse> {
  const response = await apiClient.get('/api/trip/stats')
  return response.data
}

/**
 * SSE 流式生成旅行计划 (POST + ReadableStream)
 * 返回一个 AbortController, 可用于取消请求
 */
export function streamTripPlan(
  formData: TripFormData,
  onProgress: (node: string, label: string, status: 'running' | 'done') => void,
  onComplete: (data: any, elapsed: number) => void,
  onError: (message: string) => void
): AbortController {
  const controller = new AbortController()

  fetch(`${API_BASE_URL}/api/trip/plan/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(formData),
    signal: controller.signal,
  }).then(async (response) => {
    if (!response.ok) {
      const errText = await response.text()
      onError(`请求失败: ${response.status} ${errText}`)
      return
    }

    const reader = response.body?.getReader()
    if (!reader) {
      onError('浏览器不支持流式读取')
      return
    }

    const decoder = new TextDecoder()
    let buffer = ''

    while (true) {
      const { done, value } = await reader.read()
      if (done) break

      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop() || ''

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue
        try {
          const event = JSON.parse(line.slice(6))
          if (event.type === 'progress') {
            onProgress(event.node, event.label, event.status)
          } else if (event.type === 'complete') {
            onComplete(event.data, event.elapsed_seconds)
          } else if (event.type === 'error') {
            onError(event.message)
          }
        } catch {
          // 跳过解析失败的行
        }
      }
    }
  }).catch((err) => {
    if (err.name !== 'AbortError') {
      onError(err.message || '网络连接失败')
    }
  })

  return controller
}

export default apiClient

