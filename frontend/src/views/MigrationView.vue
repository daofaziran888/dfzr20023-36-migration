<template>
  <section class="page migration-page">
    <header class="page-head">
      <div>
        <h2>批次迁移工作台</h2>
        <p class="page-desc">
          把溯源链与质量检测各存的旧批次名，迁移为带养殖区归属的统一批次标识。
          旧纸码仍可回查，质检更正与扫码发布均凭码段迁移对照单核实同一批次。
        </p>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>
    <p v-if="infoMessage" class="info-text" role="status">{{ infoMessage }}</p>

    <!-- 指标卡 -->
    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">生效映射</span>
        <strong class="stat-value">{{ activeCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待归属/待核查查验</span>
        <strong class="stat-value">{{ unresolvedCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">离线待回传</span>
        <strong class="stat-value">{{ offlineCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已回执查验</span>
        <strong class="stat-value">{{ receiptCount }}</strong>
      </article>
    </div>

    <!-- 旧码回查 -->
    <div class="panel">
      <h3>旧纸码 / 旧批次回查</h3>
      <form class="filter-bar" @submit.prevent="doLookup">
        <label class="filter-item">
          <span>纸码</span>
          <input v-model="lookupForm.paperCode" data-testid="lookup-paper" placeholder="如 QR-P88-EAST-001" />
        </label>
        <label class="filter-item">
          <span>旧批次名</span>
          <input v-model="lookupForm.legacyBatch" data-testid="lookup-legacy" placeholder="如 P88" />
        </label>
        <button class="btn" data-testid="lookup-submit" type="submit">回查真实查验</button>
      </form>

      <div v-if="lookupResult" class="lookup-result" data-testid="lookup-result">
        <p>
          有效历史回执：
          <strong :class="lookupResult.has_valid_receipt ? 'ok-text' : 'warn-text'">
            {{ lookupResult.has_valid_receipt ? '存在' : '无（归属未知不得放行）' }}
          </strong>
        </p>
        <table v-if="lookupResult.scan_history?.length" class="data-table">
          <thead>
            <tr><th>纸码</th><th>旧批次名</th><th>状态</th><th>原查验结果</th><th>回执结果</th><th>统一批次标识</th><th>养殖区</th><th>产地印章</th><th>核验责任人</th></tr>
          </thead>
          <tbody>
            <tr v-for="s in lookupResult.scan_history" :key="String(s.scan_id)" :data-status="String(s.status)">
              <td>{{ s.纸码 }}</td>
              <td>{{ s.旧批次名 }}</td>
              <td><span :class="statusClass(s.status)">{{ s.status }}</span></td>
              <td>{{ s.原查验结果 || '—' }}</td>
              <td>{{ s.回执结果 || '—' }}</td>
              <td>{{ s.统一批次标识 || '待核查' }}</td>
              <td>{{ s.养殖区 || '—' }}</td>
              <td>{{ s.产地印章 || '—' }}</td>
              <td>{{ s.核验责任人 || '—' }}</td>
            </tr>
          </tbody>
        </table>
        <p v-else class="empty-state">没有匹配的历史查验，未知归属的旧码只呈现原始码、不产生放行。</p>
      </div>
    </div>

    <!-- 码段迁移对照单 -->
    <div class="panel">
      <h3>码段迁移对照单（同名 P88 须映射为互相独立的批次身份）</h3>
      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr><th>旧批次名</th><th>统一批次标识</th><th>养殖区</th><th>码段范围</th><th>产地印章</th><th>核验责任人</th><th>状态</th><th>切换时间</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="m in mappings" :key="String(m.id)" :data-status="String(m.status)">
            <td>{{ m.旧批次名 }}</td>
            <td><strong>{{ m.统一批次标识 }}</strong></td>
            <td>{{ m.养殖区 }}</td>
            <td>{{ m.码段范围 }}</td>
            <td>{{ m.产地印章 }}</td>
            <td>{{ m.核验责任人 }}</td>
            <td><span :class="statusClass(m.status)">{{ m.status }}</span></td>
            <td>{{ m.切换时间 || '—' }}</td>
            <td class="row-actions">
              <button
                v-if="m.status === '待切换' || m.status === '待归属'"
                class="link" type="button" :data-testid="`switch-${m.id}`"
                @click="doSwitch(Number(m.id))"
              >切换映射</button>
              <span v-else class="muted">已生效</span>
            </td>
          </tr>
        </tbody>
      </table></div>
    </div>

    <!-- 扫码查验记录 -->
    <div class="panel">
      <h3>扫码查验记录（重复提交幂等，一次有效查验不双计）</h3>
      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr>
            <th>纸码</th><th>旧批次名</th><th>状态</th><th>统一批次标识</th><th>养殖区</th>
            <th>产地印章</th><th>客户端</th><th>离线</th><th>回执结果</th><th>核验责任人</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in scans" :key="String(s.id)" :data-status="String(s.status)">
            <td>{{ s.纸码 }}</td>
            <td>{{ s.旧批次名 }}</td>
            <td><span :class="statusClass(s.status)">{{ s.status }}</span></td>
            <td>{{ s.统一批次标识 || '待核查' }}</td>
            <td>{{ s.养殖区 || '—' }}</td>
            <td>{{ s.产地印章 || '—' }}</td>
            <td>{{ s.客户端 }}</td>
            <td>{{ s.离线 ? '是' : '否' }}</td>
            <td>{{ s.回执结果 || '—' }}</td>
            <td>{{ s.核验责任人 || '—' }}</td>
            <td class="row-actions">
              <button
                v-if="s.status === '待回传'"
                class="link" type="button" :data-testid="`flush-${s.id}`"
                @click="doFlush(String(s.客户事件号))"
              >复联回传</button>
              <button
                v-if="s.status === '待归属' || s.status === '待核查'"
                class="link" type="button" :data-testid="`verify-${s.id}`"
                @click="openVerify(s)"
              >人工核验</button>
            </td>
          </tr>
        </tbody>
      </table></div>
    </div>

    <!-- 人工核验弹窗 -->
    <div v-if="verifyTarget" class="modal-backdrop" data-testid="verify-modal">
      <form class="modal" @submit.prevent="doVerify">
        <h3>核验归属（责任到人后才出回执）</h3>
        <p class="muted">原始码：{{ verifyTarget.纸码 }} ｜ 旧批次名：{{ verifyTarget.旧批次名 }}</p>
        <label class="create-field">
          <span>统一批次标识</span>
          <select v-model="verifyForm.unifiedBatch" data-testid="verify-batch" required>
            <option value="" disabled>请选择生效映射</option>
            <option v-for="m in activeMappingsFor(String(verifyTarget.旧批次名))" :key="String(m.id)" :value="m.统一批次标识">
              {{ m.统一批次标识 }}（{{ m.养殖区 }} / {{ m.产地印章 }}）
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>核验责任人</span>
          <input v-model="verifyForm.responsible" data-testid="verify-owner" required placeholder="明确的核验责任人" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="verifyTarget = null">取消</button>
          <button class="btn primary" data-testid="verify-submit" type="submit">确认核验并出回执</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  flushOffline,
  listEntries,
  lookupPaperCode,
  switchMapping,
  verifyPending,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const mappings = ref<EntryRow[]>([])
const scans = ref<EntryRow[]>([])
const errorMessage = ref('')
const infoMessage = ref('')
const lookupForm = ref({ paperCode: '', legacyBatch: '' })
const lookupResult = ref<Record<string, any> | null>(null)
const verifyTarget = ref<EntryRow | null>(null)
const verifyForm = ref({ unifiedBatch: '', responsible: '' })

const activeCount = computed(() => mappings.value.filter((m) => m.status === '生效').length)
const unresolvedCount = computed(
  () => scans.value.filter((s) => s.status === '待归属' || s.status === '待核查').length,
)
const offlineCount = computed(() => scans.value.filter((s) => s.status === '待回传').length)
const receiptCount = computed(() => scans.value.filter((s) => s.status === '已回执').length)

function statusClass(status: string): string {
  if (status === '已回执' || status === '生效') return 'ok-badge'
  if (status === '待归属' || status === '待核查' || status === '待回传' || status === '待切换') return 'warn-badge'
  if (status === '已拒绝' || status === '已停用') return 'bad-badge'
  return ''
}

function activeMappingsFor(legacyBatch: string): EntryRow[] {
  return mappings.value.filter(
    (m) => m.旧批次名 === legacyBatch && (m.status === '生效' || m.status === '待切换' || m.status === '待归属'),
  )
}

async function reload() {
  errorMessage.value = ''
  try {
    const [mappingPage, scanPage] = await Promise.all([
      listEntries('batch_migration'),
      listEntries('scan_record'),
    ])
    mappings.value = mappingPage.items
    scans.value = scanPage.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '迁移数据读取失败'
  }
}

async function doSwitch(id: number) {
  errorMessage.value = ''
  infoMessage.value = ''
  const result = await switchMapping(id)
  if (!result.ok) errorMessage.value = result.message
  else infoMessage.value = result.message
  await reload()
}

async function doLookup() {
  errorMessage.value = ''
  if (!lookupForm.value.paperCode && !lookupForm.value.legacyBatch) {
    errorMessage.value = '请至少输入纸码或旧批次名'
    return
  }
  try {
    lookupResult.value = await lookupPaperCode({
      paperCode: lookupForm.value.paperCode.trim(),
      legacyBatch: lookupForm.value.legacyBatch.trim(),
    }) as Record<string, any>
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '旧码回查失败'
  }
}

async function doFlush(eventNo: string) {
  errorMessage.value = ''
  infoMessage.value = ''
  const result = await flushOffline(eventNo)
  if (!result.ok) errorMessage.value = result.message
  else infoMessage.value = result.message
  await reload()
}

function openVerify(scan: EntryRow) {
  verifyTarget.value = scan
  verifyForm.value = { unifiedBatch: '', responsible: '' }
}

async function doVerify() {
  if (!verifyTarget.value) return
  errorMessage.value = ''
  infoMessage.value = ''
  const result = await verifyPending({
    scanId: Number(verifyTarget.value.id),
    unifiedBatch: verifyForm.value.unifiedBatch,
    responsible: verifyForm.value.responsible,
  })
  if (!result.ok) {
    errorMessage.value = result.message
    return
  }
  infoMessage.value = result.message
  verifyTarget.value = null
  await reload()
}

onMounted(reload)
</script>
