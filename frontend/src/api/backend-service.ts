import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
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

// ==================== 批次迁移专用接口 ====================

export type MigrationMessage = { ok: boolean; message: string; entry?: EntryRow }

export async function switchMapping(mappingId: number): Promise<MigrationMessage> {
  const response = await request(`/api/migration/mapping/${mappingId}/switch`, { method: 'POST' })
  return await response.json()
}

export async function lookupPaperCode(params: {
  paperCode?: string
  legacyBatch?: string
}): Promise<Record<string, unknown>> {
  const query = new URLSearchParams()
  if (params.paperCode) query.set('paper_code', params.paperCode)
  if (params.legacyBatch) query.set('legacy_batch', params.legacyBatch)
  const response = await request(`/api/migration/lookup?${query.toString()}`)
  if (!response.ok) throw new Error('旧码回查失败')
  return await response.json()
}

export async function submitScan(values: Record<string, unknown>): Promise<MigrationMessage> {
  const response = await request('/api/migration/scan', {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function flushOffline(eventNo: string): Promise<MigrationMessage> {
  const response = await request('/api/migration/scan/flush', {
    method: 'POST',
    body: JSON.stringify({ event_no: eventNo }),
  })
  return await response.json()
}

export async function verifyPending(payload: {
  scanId: number
  unifiedBatch: string
  responsible: string
}): Promise<MigrationMessage> {
  const response = await request('/api/migration/scan/verify', {
    method: 'POST',
    body: JSON.stringify({
      scan_id: payload.scanId,
      unified_batch: payload.unifiedBatch,
      responsible: payload.responsible,
    }),
  })
  return await response.json()
}

export async function correctQuality(payload: {
  reportId: number
  unifiedBatch: string
  newGrade: string
  newResult?: string
  operator?: string
}): Promise<MigrationMessage> {
  const response = await request('/api/migration/quality/correct', {
    method: 'POST',
    body: JSON.stringify({
      report_id: payload.reportId,
      unified_batch: payload.unifiedBatch,
      new_grade: payload.newGrade,
      new_result: payload.newResult ?? '',
      operator: payload.operator ?? '',
    }),
  })
  return await response.json()
}
