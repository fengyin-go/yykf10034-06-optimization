import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

export async function fetchCrossModuleSnapshot(): Promise<any> {
  const response = await request('/api/_cross/snapshot')
  if (!response.ok) throw new Error('跨模块快照读取失败')
  return await response.json()
}

export async function executeDataFlow(
  flowName: string,
  params: string | null = null,
): Promise<any> {
  const response = await request('/api/_cross/dataflow', {
    method: 'POST',
    body: JSON.stringify({ action: flowName, remark: params || '' }),
  })
  return await response.json()
}

// ── 成绩轮次批量确认 / 排名晋级 ──
export type BatchResponse = {
  ok: boolean
  message: string
  data: Record<string, any> | null
}

async function postJson(path: string, body: Record<string, any>): Promise<BatchResponse> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  if (!response.ok) throw new Error('批量办理接口请求失败')
  return await response.json()
}

/** 按赛事 + 轮次圈定一轮成绩，生成批次确认回执。 */
export function createScoreBatch(event: string, round: string): Promise<BatchResponse> {
  return postJson('/api/score-batches', { event, round })
}

/** 办理或重试批次（逐条确认、冻结跳过、幂等续做）。 */
export function processScoreBatch(batchId: number): Promise<BatchResponse> {
  return postJson(`/api/score-batches/${batchId}/process`, {})
}

/** 重开批次查看两场状态并找回等待处理的比赛。 */
export function reopenScoreBatch(batchId: number): Promise<BatchResponse> {
  return postJson(`/api/score-batches/${batchId}/reopen`, {})
}

/** 排名统计晋级前读取该轮回执，分开校验可用分数与受申诉影响资格。 */
export function reviewPromotion(event: string, round: string): Promise<BatchResponse> {
  return postJson('/api/ranking/promotion-review', { event, round })
}

/** 确认晋级：只确认资格可用的队伍排名。 */
export function confirmPromotion(event: string, round: string): Promise<BatchResponse> {
  return postJson('/api/ranking/promotion-confirm', { event, round })
}
