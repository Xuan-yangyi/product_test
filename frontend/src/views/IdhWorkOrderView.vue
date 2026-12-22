<template>
  <div class="idh-view">
    <h2 class="page-title">IDH 工单</h2>

    <!-- 对接配置 -->
    <el-card shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>协同平台配置</span>
          <el-tag size="small" :type="cfg.enabled ? 'success' : 'info'">
            {{ cfg.enabled ? '已启用' : '未启用' }}
          </el-tag>
        </div>
      </template>
      <el-form :inline="true" label-width="90px">
        <el-form-item label="平台地址">
          <el-input v-model="form.base_url" placeholder="http://<平台IP>:<端口>" style="width: 260px" />
        </el-form-item>
        <el-form-item label="工单号">
          <el-input v-model="form.wo_no" placeholder="可留空（仅用产测码接口）" style="width: 200px" />
        </el-form-item>
        <el-form-item label="产测码">
          <el-input v-model="form.test_code" type="password" show-password maxlength="8"
                    @input="form.test_code = (form.test_code || '').toUpperCase()"
                    :placeholder="cfg.test_code_set ? '已配置，留空则保持不变' : '6 位数字或 8 位字母数字'"
                    style="width: 220px" />
        </el-form-item>
        <el-form-item label="产品线">
          <el-select v-model="form.line" style="width: 120px">
            <el-option label="SE9" value="SE9" />
            <el-option label="SE13" value="SE13" />
            <el-option label="A2" value="A2" />
            <el-option label="SM13" value="SM13" />
          </el-select>
        </el-form-item>
        <el-form-item label="自动回填">
          <el-switch v-model="form.auto_fill" />
        </el-form-item>
        <el-form-item label="本机分段">
          <el-switch v-model="form.partition.enabled" />
        </el-form-item>
        <el-form-item v-if="form.partition.enabled" label="本机序号">
          <span class="seg-label">第</span>
          <el-input-number v-model="form.partition.index" :min="1" :max="form.partition.total"
                           :controls="false" size="small" style="width: 60px" />
          <span class="seg-label">/ 共</span>
          <el-input-number v-model="form.partition.total" :min="1" :max="999"
                           :controls="false" size="small" style="width: 66px" />
          <span class="seg-label">台</span>
        </el-form-item>
        <el-form-item v-if="form.partition.enabled" label="段长">
          <el-input-number v-model="form.partition.segment_size" :min="0" :max="99999"
                           :controls="false" size="small" style="width: 80px" />
          <span class="seg-label">0 = 自动（生产数量 ÷ 台数）</span>
        </el-form-item>
        <el-form-item v-if="form.partition.enabled" label="回填后释放">
          <el-switch v-model="form.partition.auto_release" />
          <span class="seg-label">整批回填成功后自动释放未使用的号</span>
        </el-form-item>
        <el-form-item label="启用对接">
          <el-switch v-model="form.enabled" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="saving" @click="saveConfig">保存配置</el-button>
        </el-form-item>
      </el-form>
      <div class="hint">
        产测码为平台唯一凭证，保存后不回显；建议启用「自动回填」，测试完成后自动上报结果。
      </div>
      <div v-if="form.partition.enabled" class="hint">
        本机分段：同一工单每台盒子必须填不同序号，否则会抢同一个 SN。归属按 SN 尾号判定，
        刷新页面重新拉取也不会错位；本段用完要交给别的盒子时，改「共几台」或段长即可。
      </div>
    </el-card>

    <!-- 工单信息 -->
    <el-card shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>工单信息</span>
          <div class="head-actions">
            <el-button size="small" :loading="loading" @click="fetchOrder">拉取工单</el-button>
            <el-button size="small" :loading="previewing"
                       :disabled="!order || !form.partition.enabled" @click="previewSegment">预览号段</el-button>
            <el-button size="small" type="primary" :loading="importing"
                       :disabled="!order" @click="importSns">导入待测 SN</el-button>
            <el-button size="small" type="warning" :loading="releasing"
                       :disabled="!order || !form.partition.enabled"
                       @click="releasePool">释放本机号段</el-button>
            <el-button size="small" type="success" :loading="filling"
                       :disabled="!cfg.test_code_set" @click="fillResults">回填测试结果</el-button>
          </div>
        </div>
      </template>

      <el-empty v-if="!order" description="点击「拉取工单」获取生产信息与待测 SN" :image-size="80" />
      <template v-else>
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="工单号">{{ order.wo_no || '-' }}</el-descriptions-item>
          <el-descriptions-item label="产测码">{{ order.test_code || '-' }}</el-descriptions-item>
          <el-descriptions-item label="产测任务号">{{ order.task_no || '-' }}</el-descriptions-item>
          <el-descriptions-item label="IDH 生产商">{{ order.idh_id || '-' }}</el-descriptions-item>
          <el-descriptions-item label="终端客户">{{ order.customer_id || '-' }}</el-descriptions-item>
          <el-descriptions-item label="生产型号">{{ order.product_model || '-' }}</el-descriptions-item>
          <el-descriptions-item label="BOM 版本">{{ order.bom_ver || '-' }}</el-descriptions-item>
          <el-descriptions-item label="固件版本">{{ order.firmware_ver || '-' }}</el-descriptions-item>
          <el-descriptions-item label="生产数量">{{ order.production_qty ?? '-' }}</el-descriptions-item>
          <el-descriptions-item label="待测 SN">{{ order.sn_count ?? 0 }}</el-descriptions-item>
          <el-descriptions-item label="备注" :span="3">{{ order.production_notes || '-' }}</el-descriptions-item>
        </el-descriptions>

        <div v-if="order.lines && order.lines.length" class="lines">
          <span class="lines-title">物料明细：</span>
          <el-tag v-for="l in order.lines" :key="l.material_code" size="small" class="line-tag">
            {{ l.material_code }} × {{ l.qty_ordered }}
          </el-tag>
        </div>

        <div v-if="segment" class="segment-bar">
          <el-tag size="small" type="info">
            本机第 {{ segment.slice.index }}/{{ segment.slice.total }} 台
          </el-tag>
          <el-tag v-if="segment.slice.range" size="small">
            尾号 {{ segment.slice.range[0] }}~{{ segment.slice.range[1] }}
          </el-tag>
          <el-tag v-else-if="segment.slice.mode === 'mod'" size="small">哈希分片</el-tag>
          <span class="seg-text">
            本段待测 <b>{{ segment.slice.matched }}</b> 个 / 工单待测 {{ segment.pending_total }} 个
            <template v-if="segment.in_pool !== undefined">，已在本地号池 {{ segment.in_pool }} 个</template>
          </span>
        </div>

        <div class="sn-head">
          <span>待测 SN（{{ order.sn_list.length }}）</span>
          <el-button size="small" text @click="copySns">复制全部</el-button>
        </div>
        <el-table :data="snRows" size="small" height="320">
          <el-table-column type="index" label="#" width="60" />
          <el-table-column prop="sn" label="SN" min-width="200" />
          <el-table-column v-if="hasItems" prop="device_sn" label="Device SN" min-width="180" />
          <el-table-column v-if="hasItems" prop="mac0" label="MAC0" min-width="150" />
          <el-table-column v-if="hasItems" prop="mac1" label="MAC1" min-width="150" />
        </el-table>

        <div class="station-bar">
          <span class="station-title">工位任务：</span>
          <el-checkbox-group v-model="selectedStations">
            <el-checkbox v-for="s in enabledStations" :key="s.no" :label="s.no">
              {{ s.name }}（{{ s.ip }}）
            </el-checkbox>
          </el-checkbox-group>
          <el-button type="primary" size="small" :loading="creating"
                     :disabled="!selectedStations.length" @click="createStationTasks">
            创建任务（{{ selectedStations.length }} 个工位）
          </el-button>
          <el-button size="small" @click="openStationDialog">配置工位</el-button>
        </div>

        <div v-if="order.oem_config" class="opts">
          <span class="station-title">OEM 配置：</span>
          <el-tag v-for="(v, k) in order.oem_config" :key="k" size="small" class="opt-tag">
            {{ k }}={{ v }}
          </el-tag>
        </div>

        <div v-if="order.test_items && order.test_items.length" class="opts">
          <span class="station-title">测试项（{{ order.test_items.length }}）：</span>
          <el-tag v-for="it in order.test_items" :key="it.id || it.code" size="small"
                  type="success" class="opt-tag">
            {{ it.name || it.code }}
          </el-tag>
        </div>
      </template>
    </el-card>

    <!-- 工位配置 -->
    <el-dialog v-model="stationDialog" title="工位号 ↔ 固定 IP 配置" width="620px">
      <el-table :data="stationForm" size="small">
        <el-table-column label="工位号" width="100">
          <template #default="{ row }">
            <el-input-number v-model="row.no" :min="1" :max="10" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="名称" min-width="120">
          <template #default="{ row }"><el-input v-model="row.name" size="small" /></template>
        </el-table-column>
        <el-table-column label="固定 IP" min-width="160">
          <template #default="{ row }"><el-input v-model="row.ip" size="small" placeholder="192.168.150.11" /></template>
        </el-table-column>
        <el-table-column label="启用" width="80">
          <template #default="{ row }"><el-switch v-model="row.enabled" /></template>
        </el-table-column>
        <el-table-column width="60">
          <template #default="{ $index }">
            <el-button text type="danger" size="small" @click="stationForm.splice($index, 1)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-button size="small" class="add-station" @click="addStationRow">添加工位</el-button>
      <template #footer>
        <el-button @click="stationDialog = false">取消</el-button>
        <el-button type="primary" :loading="savingStations" @click="saveStations">保存</el-button>
      </template>
    </el-dialog>

    <!-- 回填结果预览 -->
    <el-card v-if="fillResult" shadow="never" class="section-card">
      <template #header><span>回填结果</span></template>
      <el-alert :title="fillResult.message" :type="fillResult.ok ? 'success' : 'error'" :closable="false">
        <div v-if="fillResult.detail">{{ fillResult.detail }}</div>
      </el-alert>
    </el-card>

    <!-- 待回传队列：断网时排队的回填报文 -->
    <el-card shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>
            待回传
            <el-tag size="small" :type="outbox.pending > 0 ? 'warning' : 'success'"
                    style="margin-left: 8px">
              {{ outbox.pending }} 条
            </el-tag>
          </span>
          <div class="head-actions">
            <el-button size="small" @click="loadOutbox">刷新</el-button>
            <el-button size="small" type="primary" :loading="retrying"
                       :disabled="!outbox.pending" @click="retryOutbox">立即补传</el-button>
          </div>
        </div>
      </template>
      <div class="hint">
        产线无网络时回填报文不会丢：先存本机数据库并在这里排队，网络恢复后每 60 秒自动补传。
      </div>
      <el-empty v-if="!outbox.items.length" description="没有待回传记录" :image-size="60" />
      <el-table v-else :data="outbox.items" size="small" height="260">
        <el-table-column prop="sn" label="SN" min-width="180" />
        <el-table-column prop="status" label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'sent' ? 'success' : (row.attempts ? 'danger' : 'warning')">
              {{ row.status === 'sent' ? '已回传' : (row.attempts ? '重试中' : '待回传') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="attempts" label="次数" width="70" />
        <el-table-column prop="next_retry_at" label="下次重试" width="160" />
        <el-table-column prop="last_error" label="失败原因" min-width="200" show-overflow-tooltip />
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
defineOptions({ name: 'IdhWorkOrderView' })
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import http from '@/api/http'

const cfg = ref<any>({ enabled: false, base_url: '', wo_no: '', test_code_set: false, auto_fill: true, line: 'SE13' })
const form = reactive({
  enabled: false, base_url: '', wo_no: '', test_code: '', auto_fill: true, line: 'SE13',
  // 本机号段：多台盒子同时生产时各自领一段，归属按 SN 尾号判定
  partition: {
    enabled: false, index: 1, total: 1, segment_size: 0,
    mode: 'auto', auto_release: true, release_on_single_fill: false,
  },
})
const saving = ref(false)
const loading = ref(false)
const importing = ref(false)
const filling = ref(false)
const previewing = ref(false)
const releasing = ref(false)
const order = ref<any>(null)
// 工位号 ↔ 固定 IP 配置 / 批量建任务
const stations = ref<any[]>([])
const selectedStations = ref<number[]>([])
const creating = ref(false)
const stationDialog = ref(false)
const stationForm = ref<any[]>([])
const savingStations = ref(false)
const prodCfg = ref<any>({})
const segment = ref<any>(null)
const fillResult = ref<any>(null)

// 待回传队列（断网排队 + 自动补传）
const outbox = reactive<any>({ pending: 0, sent: 0, items: [] })
const retrying = ref(false)

const enabledStations = computed(() => stations.value.filter((s: any) => s.enabled))
const hasItems = computed(() => Array.isArray(order.value?.items) && order.value.items.length > 0)
const snRows = computed(() => {
  const items = order.value?.items
  if (Array.isArray(items) && items.length) return items
  return (order.value?.sn_list || []).map((sn: string) => ({ sn }))
})

// 统一取后端 detail：axios 错误体在 error.response.data.detail
function errMsg(e: any, fallback: string) {
  return e?.response?.data?.detail || e?.message || fallback
}

function applyCfg(c: any) {
  cfg.value = c || {}
  form.enabled = !!c?.enabled
  form.base_url = c?.base_url || ''
  form.wo_no = c?.wo_no || ''
  form.test_code = ''
  form.auto_fill = c?.auto_fill !== false
  form.line = c?.line || 'SE13'
  const p = c?.partition || {}
  form.partition.enabled = !!p.enabled
  form.partition.index = Number(p.index || 1)
  form.partition.total = Number(p.total || 1)
  form.partition.segment_size = Number(p.segment_size || 0)
  form.partition.mode = p.mode || 'auto'
  form.partition.auto_release = p.auto_release !== false
  form.partition.release_on_single_fill = !!p.release_on_single_fill
}

async function loadConfig() {
  try {
    applyCfg(await http.get('/idh/config', { silent: true } as any))
  } catch (e) {}
}

async function saveConfig() {
  saving.value = true
  try {
    const payload: any = { ...form }
    // 先夹一次，避免「共几台」改小后本机序号越界被后端 400
    if (payload.partition.index > payload.partition.total) {
      payload.partition.index = payload.partition.total
    }
    if (!payload.test_code) delete payload.test_code
    applyCfg(await http.post('/idh/config', payload, { silent: true } as any))
    ElMessage.success('配置已保存')
  } catch (e: any) {
    ElMessage.error(errMsg(e, '保存失败'))
  } finally {
    saving.value = false
  }
}

async function fetchOrder() {
  loading.value = true
  fillResult.value = null
  segment.value = null
  try {
    const res: any = await http.post('/idh/work-order', {}, { timeout: 30000, silent: true } as any)
    order.value = res.data
    ElMessage.success(`工单 ${res.data.wo_no}，待测 ${res.data.sn_count} 个 SN`)
  } catch (e: any) {
    ElMessage.error(errMsg(e, '拉取工单失败'))
  } finally {
    loading.value = false
  }
}

async function previewSegment() {
  previewing.value = true
  try {
    const res: any = await http.get('/idh/segment', { timeout: 30000, silent: true } as any)
    segment.value = res.data
    const s = res.data.slice || {}
    ElMessage.success(`本机第 ${s.index}/${s.total} 台，本段待测 ${s.matched} 个`)
  } catch (e: any) {
    ElMessage.error(errMsg(e, '预览号段失败'))
  } finally {
    previewing.value = false
  }
}

async function importSns() {
  importing.value = true
  try {
    const res: any = await http.post('/idh/import', {}, { timeout: 60000, silent: true } as any)
    const d = res.data || {}
    if (d.slice) {
      segment.value = { slice: d.slice, pending_total: d.pending_total ?? order.value?.sn_count ?? 0 }
    }
    ElMessage.success(d.message || '导入完成')
  } catch (e: any) {
    ElMessage.error(errMsg(e, '导入失败'))
  } finally {
    importing.value = false
  }
}

async function releasePool() {
  releasing.value = true
  try {
    // 先 dry_run 拿清单，操作员确认后再真删；绑定记录始终保留
    const dry: any = await http.post('/idh/release', { dry_run: true }, { silent: true } as any)
    const d = dry.data || {}
    if (!d.to_release) {
      ElMessage.info('本机号池没有未使用的号需要释放')
      return
    }
    await ElMessageBox.confirm(
      `将释放 ${d.to_release} 个未使用 SN（已用 ${d.kept_used} 个与全部绑定记录保留）。` +
      `删除前会先落一份 CSV，确认继续？`,
      '释放本机号段', { type: 'warning', confirmButtonText: '释放', cancelButtonText: '取消' },
    )
    const res: any = await http.post('/idh/release', { dry_run: false }, { timeout: 30000, silent: true } as any)
    const r = res.data || {}
    ElMessage.success(`已释放 ${r.released ?? 0} 个未使用 SN`)
  } catch (e: any) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(errMsg(e, '释放失败'))
  } finally {
    releasing.value = false
  }
}

async function fillResults() {
  filling.value = true
  fillResult.value = null
  try {
    const res: any = await http.post('/idh/fill', {}, { timeout: 60000, silent: true } as any)
    const rel = res.data?.release
    fillResult.value = {
      ok: true, message: res.message || '回填成功',
      detail: [
        res.data?.updated ? `已回填 ${res.data.updated} 个 SN` : '',
        rel?.released ? `已释放 ${rel.released} 个未使用 SN` : '',
      ].filter(Boolean).join('；'),
    }
    ElMessage.success('回填成功')
  } catch (e: any) {
    const msg = errMsg(e, '回填失败')
    fillResult.value = { ok: false, message: msg, detail: '' }
    ElMessage.error(msg)
  } finally {
    filling.value = false
  }
}

async function loadOutbox() {
  try {
    const res: any = await http.get('/idh/outbox', { silent: true } as any)
    outbox.pending = res?.pending ?? 0
    outbox.sent = res?.sent ?? 0
    outbox.items = res?.items || []
  } catch (e: any) {
    // 队列读不到不影响主流程，静默失败
  }
}

async function retryOutbox() {
  retrying.value = true
  try {
    const res: any = await http.post('/idh/outbox/retry', {}, { timeout: 60000, silent: true } as any)
    const d = res?.data || {}
    ElMessage.success(d.message || `补传完成：成功 ${d.sent ?? 0}，失败 ${d.failed ?? 0}`)
    await loadOutbox()
  } catch (e: any) {
    ElMessage.error(errMsg(e, '补传失败'))
  } finally {
    retrying.value = false
  }
}

function copySns() {
  const text = (order.value?.sn_list || []).join('\n')
  if (!text) return
  navigator.clipboard?.writeText(text).then(
    () => ElMessage.success('SN 列表已复制'),
    () => ElMessage.warning('复制失败，请手动选择'),
  )
}

async function loadStations() {
  try {
    const r: any = await http.get('/production/stations', { silent: true } as any)
    stations.value = r?.stations || []
    selectedStations.value = stations.value.filter((s: any) => s.enabled).map((s: any) => s.no)
  } catch {
    stations.value = []
  }
}

async function loadProdConfig() {
  try {
    prodCfg.value = await http.get('/production/config', { silent: true } as any)
  } catch {
    prodCfg.value = {}
  }
}

function addStationRow() {
  const used = stationForm.value.map((r: any) => r.no)
  let no = 1
  while (used.includes(no) && no <= 10) no++
  stationForm.value.push({ no: Math.min(no, 10), name: `工位${no}`, ip: '', enabled: true })
}

function openStationDialog() {
  stationForm.value = JSON.parse(JSON.stringify(stations.value))
  if (!stationForm.value.length) addStationRow()
  stationDialog.value = true
}

async function saveStations() {
  savingStations.value = true
  try {
    const r: any = await http.put('/production/stations', { stations: stationForm.value },
      { timeout: 15000 } as any)
    stations.value = r?.stations || []
    selectedStations.value = stations.value.filter((s: any) => s.enabled).map((s: any) => s.no)
    stationDialog.value = false
    ElMessage.success('工位配置已保存')
  } catch (e: any) {
    ElMessage.error(errMsg(e, '保存工位配置失败'))
  } finally {
    savingStations.value = false
  }
}

async function createStationTasks() {
  if (!order.value) { ElMessage.warning('请先拉取工单'); return }
  if (!selectedStations.value.length) { ElMessage.warning('请选择工位'); return }
  creating.value = true
  try {
    // 3.0.1：先在 IDH 侧创建产测任务，拿到 task_no/task_id 与最新配置快照
    let snap: any = order.value
    try {
      const t: any = await http.post('/idh/task', {}, { timeout: 30000, silent: true } as any)
      snap = t?.data || snap
      order.value = { ...order.value, ...snap }
    } catch (e: any) {
      // 老平台无 /task 接口时，退回用当前工单快照建本地任务
      ElMessage.warning(`IDH 创建测试任务失败，使用当前工单信息：${errMsg(e, '未知错误')}`)
    }
    const oem = snap.oem_config || {}
    const body: any = {
      station_nos: selectedStations.value,
      wo_no: snap.wo_no || order.value.wo_no || '',
      wo_id: snap.wo_id || '',
      test_code: snap.test_code || '',
      idh_task_no: snap.task_no || '',
      idh_task_id: snap.task_id || '',
      test_options: snap.test_options || {},
      line: oem.product || 'SM13',
      product_type: oem.product_type || '',
      module_type: oem.module_type || '',
      dts_type: oem.dts_type || '',
      restore_dts: oem.dts_type || '',
      product: oem.product || '',
      chip: oem.chip || '',
      hw_version: oem.hw_version || '',
      firmware: prodCfg.value?.firmware?.file || '',
      profile: prodCfg.value?.test?.profile || '',
      test_type: prodCfg.value?.test?.test_type || '',
    }
    const r: any = await http.post('/production/loop/tasks/batch', body,
      { timeout: 60000 } as any)
    const d = r?.data || {}
    const items = d.items || []
    const errors = d.errors || []
    if (errors.length) {
      ElMessage.warning(`创建 ${items.length} 个任务，失败 ${errors.length} 个：` +
        errors.map((e: any) => `工位${e.station_no} ${e.error}`).join('；'))
    } else {
      ElMessage.success(`已创建 ${items.length} 个工位任务`)
    }
  } catch (e: any) {
    ElMessage.error(errMsg(e, '创建工位任务失败'))
  } finally {
    creating.value = false
  }
}

onMounted(() => {
  loadConfig()
  loadOutbox()
  loadStations()
  loadProdConfig()
})
</script>

<style scoped>
.idh-view { max-width: 1400px; margin: 0 auto; }
.page-title { font-size: 24px; margin-bottom: 16px; }
.section-card { margin-bottom: 16px; background-color: var(--bg-card); border-color: var(--border-color); }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.head-actions { display: flex; align-items: center; gap: 8px; }
.hint { font-size: 12px; color: var(--text-secondary); }
.lines { margin: 12px 0; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.lines-title { font-size: 13px; color: var(--text-secondary); }
.line-tag { margin-right: 4px; }
.sn-head { display: flex; align-items: center; justify-content: space-between; margin: 12px 0 8px; font-weight: 600; }
.seg-label { margin: 0 4px; font-size: 12px; color: var(--text-secondary); }
.segment-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 12px 0 4px; }
.seg-text { font-size: 13px; color: var(--text-secondary); }
</style>
