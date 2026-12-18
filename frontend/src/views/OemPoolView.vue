<template>
  <div class="oem-view">
    <h2 class="page-title">OEM 数据</h2>

    <div class="line-bar">
      <el-radio-group v-model="activeLine" @change="onLineChange">
        <el-radio-button label="A2">A2</el-radio-button>
        <el-radio-button label="SE13">SE13</el-radio-button>
        <el-radio-button label="SM13">SM13</el-radio-button>
      </el-radio-group>
      <span class="line-dir">
        目录：<code>{{ lineInfo.dir }}</code>
        <el-tag size="small" :type="lineInfo.sn_pool_exists ? 'success' : 'info'">
          sn_pool.csv {{ lineInfo.sn_pool_exists ? '已存在' : '未放置' }}
        </el-tag>
        <el-tag size="small" :type="lineInfo.mac_pool_exists ? 'success' : 'info'">
          mac_pool.csv {{ lineInfo.mac_pool_exists ? '已存在' : '未放置' }}
        </el-tag>
      </span>
    </div>

    <div class="pool-row">
      <!-- SN 池 -->
      <el-card shadow="never" class="pool-card">
        <template #header>
          <div class="card-head">
            <span>SN 号池</span>
            <div class="head-actions">
              <el-tag size="small" type="success">unused {{ snCounts.unused || 0 }}</el-tag>
              <el-tag size="small" type="warning">reserved {{ snCounts.reserved || 0 }}</el-tag>
              <el-tag size="small" type="info">used {{ snCounts.used || 0 }}</el-tag>
              <el-upload :show-file-list="false" :before-upload="(f:any)=>importCsv('sn', f)">
                <el-button size="small" type="primary">上传 SN CSV</el-button>
              </el-upload>
              <el-button size="small" @click="importFromDir('sn')">固定名导入</el-button>
              <el-select v-model="snFile" size="small" placeholder="选择 CSV" style="width: 160px" @focus="loadFiles">
                <el-option v-for="f in files" :key="f.name" :label="f.name" :value="f.name" />
              </el-select>
              <el-button size="small" @click="importSelected('sn')" :disabled="!snFile">导入所选</el-button>
            </div>
          </div>
        </template>
        <div class="filters">
          <el-input v-model="snQuery" size="small" placeholder="搜索 SN" clearable style="width: 180px"
                    @keyup.enter="loadSn" @clear="loadSn" />
          <el-select v-model="snStatus" size="small" clearable placeholder="全部状态" style="width: 130px" @change="loadSn">
            <el-option label="unused" value="unused" />
            <el-option label="reserved" value="reserved" />
            <el-option label="used" value="used" />
          </el-select>
          <el-select v-model="snBatch" size="small" clearable placeholder="全部批次" style="width: 190px" @change="snPage = 1; loadSn()">
            <el-option v-for="b in snBatches" :key="b.batch"
                       :label="`${b.batch || '未命名'}（未使用 ${b.unused ?? 0}）`" :value="b.batch" />
          </el-select>
          <el-button size="small" @click="loadSn">刷新</el-button>
        </div>
        <el-table :data="snItems" size="small" height="360">
          <el-table-column prop="id" label="#" width="60" />
          <el-table-column prop="sn0" label="SN0" min-width="170" />
          <el-table-column prop="sn1" label="SN1" min-width="170" />
          <el-table-column label="状态" width="140">
            <template #default="{ row }">
              <el-tooltip :content="statusTip(row)" :disabled="!statusTip(row)">
                <el-tag size="small" :type="statusType(row.status)">{{ statusText(row) }}</el-tag>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column prop="batch" label="批次" width="140" />
          <el-table-column prop="used_at" label="使用时间" width="160" />
        </el-table>
        <el-pagination v-model:current-page="snPage" :page-size="20" :total="snTotal"
                       layout="prev, pager, next" @current-change="loadSn" small />
      </el-card>

      <!-- MAC 池 -->
      <el-card shadow="never" class="pool-card">
        <template #header>
          <div class="card-head">
            <span>MAC 号池</span>
            <div class="head-actions">
              <el-tag size="small" type="success">unused {{ macCounts.unused || 0 }}</el-tag>
              <el-tag size="small" type="warning">reserved {{ macCounts.reserved || 0 }}</el-tag>
              <el-tag size="small" type="info">used {{ macCounts.used || 0 }}</el-tag>
              <el-upload :show-file-list="false" :before-upload="(f:any)=>importCsv('mac', f)">
                <el-button size="small" type="primary">上传 MAC CSV</el-button>
              </el-upload>
              <el-button size="small" @click="importFromDir('mac')">固定名导入</el-button>
              <el-select v-model="macFile" size="small" placeholder="选择 CSV" style="width: 160px" @focus="loadFiles">
                <el-option v-for="f in files" :key="f.name" :label="f.name" :value="f.name" />
              </el-select>
              <el-button size="small" @click="importSelected('mac')" :disabled="!macFile">导入所选</el-button>
            </div>
          </div>
        </template>
        <div class="filters">
          <el-input v-model="macQuery" size="small" placeholder="搜索 MAC" clearable style="width: 180px"
                    @keyup.enter="loadMac" @clear="loadMac" />
          <el-select v-model="macStatus" size="small" clearable placeholder="全部状态" style="width: 130px" @change="loadMac">
            <el-option label="unused" value="unused" />
            <el-option label="reserved" value="reserved" />
            <el-option label="used" value="used" />
          </el-select>
          <el-select v-model="macBatch" size="small" clearable placeholder="全部批次" style="width: 190px" @change="macPage = 1; loadMac()">
            <el-option v-for="b in macBatches" :key="b.batch"
                       :label="`${b.batch || '未命名'}（未使用 ${b.unused ?? 0}）`" :value="b.batch" />
          </el-select>
          <el-button size="small" @click="loadMac">刷新</el-button>
        </div>
        <el-table :data="macItems" size="small" height="360">
          <el-table-column prop="id" label="#" width="60" />
          <el-table-column prop="mac0" label="MAC0" min-width="150" />
          <el-table-column prop="mac1" label="MAC1" min-width="150" />
          <el-table-column label="状态" width="140">
            <template #default="{ row }">
              <el-tooltip :content="statusTip(row)" :disabled="!statusTip(row)">
                <el-tag size="small" :type="statusType(row.status)">{{ statusText(row) }}</el-tag>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column prop="batch" label="批次" width="140" />
          <el-table-column prop="used_at" label="使用时间" width="160" />
        </el-table>
        <el-pagination v-model:current-page="macPage" :page-size="20" :total="macTotal"
                       layout="prev, pager, next" @current-change="loadMac" small />
      </el-card>
    </div>

    <!-- 绑定总表 -->
    <el-card shadow="never" class="bind-card">
      <template #header>
        <div class="card-head">
          <span>SN ↔ MAC 绑定总表</span>
          <div class="head-actions">
            <el-input v-model="bindQuery" size="small" placeholder="搜索 SN / MAC" clearable
                      style="width: 180px" @keyup.enter="loadBindings" @clear="loadBindings" />
            <el-date-picker v-model="bindRange" type="daterange" size="small"
                            value-format="YYYY-MM-DD" range-separator="至"
                            start-placeholder="开始" end-placeholder="结束" style="width: 240px" />
            <el-button size="small" @click="loadBindings">查询</el-button>
            <el-button size="small" type="success" @click="exportCsv">导出 CSV</el-button>
          </div>
        </div>
      </template>
      <el-table :data="bindings" size="small" height="360">
        <el-table-column prop="id" label="#" width="60" />
        <el-table-column prop="sn0" label="SN0" min-width="160" />
        <el-table-column prop="sn1" label="SN1" min-width="160" />
        <el-table-column prop="mac0" label="MAC0" width="140" />
        <el-table-column prop="mac1" label="MAC1" width="140" />
        <el-table-column prop="product_type" label="PRODUCT_TYPE" width="120" />
        <el-table-column prop="module_type" label="MODULE_TYPE" width="140" />
        <el-table-column prop="dts_type" label="DTS_TYPE" min-width="170" />
        <el-table-column prop="device_ip" label="设备IP" width="130" />
        <el-table-column prop="operator" label="操作员" width="90" />
        <el-table-column prop="burned_at" label="烧录时间" width="160" />
        <el-table-column label="结果" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.result === 'pass' ? 'success' : 'danger'">{{ row.result }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="bindPage" :page-size="20" :total="bindTotal"
                     layout="prev, pager, next" @current-change="loadBindings" small />
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import http from '@/api/http'
import { useProductLine } from '@/stores/productLine'

const snItems = ref<any[]>([])
const macItems = ref<any[]>([])
const snCounts = ref<any>({})
const macCounts = ref<any>({})
const snQuery = ref('')
const macQuery = ref('')
const snStatus = ref('')
const macStatus = ref('')
const snBatch = ref('')
const macBatch = ref('')
const snBatches = ref<any[]>([])
const macBatches = ref<any[]>([])
const snPage = ref(1)
const macPage = ref(1)
const snTotal = ref(0)
const macTotal = ref(0)

// 默认跟随顶部产品线，避免在 SM13 产线上把号误导进 SE13 号池
const LINE_BY_PRODUCT: Record<string, string> = { Athena2: 'A2', X2: 'SE13', SM13: 'SM13' }
const activeLine = ref(LINE_BY_PRODUCT[useProductLine().current.value] || 'SE13')
const lineInfo = ref<any>({})
const linesInfo = ref<any>({})
const files = ref<any[]>([])
const snFile = ref('')
const macFile = ref('')

const bindings = ref<any[]>([])
const bindQuery = ref('')
const bindRange = ref<string[]>([])
const bindPage = ref(1)
const bindTotal = ref(0)

function statusType(s: string) {
  return s === 'unused' ? 'success' : s === 'reserved' ? 'warning' : 'info'
}

function statusText(row: any) {
  const map: Record<string, string> = {
    unused: '未使用', reserved: '占用中', burning: '烧录中',
    used: '已使用', failed: '烧录失败',
  }
  const base = map[row?.status] || row?.status || '-'
  // 号被别的产品线烧掉时，本线这一行会同步成「已使用」，标注来源线避免误解
  if (row?.status === 'used' && row.used_line && row.used_line !== activeLine.value) {
    return `${base}（${row.used_line}）`
  }
  return base
}

function statusTip(row: any) {
  // 只有「已使用」才提示来源线；failed/reserved 行即便回查到他线绑定也不该混着说
  if (row?.status !== 'used' || !row.used_line) return ''
  return `${row.used_line} 烧录${row.used_device_ip ? `，设备 ${row.used_device_ip}` : ''}`
}

onMounted(async () => {
  await loadLines()
  await loadFiles()
  await Promise.all([loadSn(), loadMac(), loadBindings()])
})

async function loadFiles(useLast = true) {
  try {
    const res: any = await http.get('/oem/files', { params: { line: activeLine.value } })
    files.value = res.files || []
    if (useLast) {
      if (res.last?.sn) snFile.value = res.last.sn
      if (res.last?.mac) macFile.value = res.last.mac
    }
  } catch (e) {}
}

async function loadLines() {
  try {
    const res: any = await http.get('/oem/lines')
    linesInfo.value = res.lines || {}
    lineInfo.value = linesInfo.value[activeLine.value] || {}
  } catch (e) {}
}

async function onLineChange() {
  await loadLines()
  await loadFiles()
  snPage.value = 1; macPage.value = 1; bindPage.value = 1
  // 批次属于具体产品线，切产品线时必须清掉，否则新线查不到数据
  snBatch.value = ''
  macBatch.value = ''
  await Promise.all([loadSn(), loadMac(), loadBindings()])
}

async function loadSn() {
  try {
    const res: any = await http.get('/oem/pool/sn', {
      params: { q: snQuery.value, status: snStatus.value, batch: snBatch.value,
                page: snPage.value, page_size: 20, line: activeLine.value },
    })
    snItems.value = res.items || []
    snTotal.value = res.total || 0
    snCounts.value = res.counts || {}
    snBatches.value = res.batches || []
  } catch (e) {}
}

async function loadMac() {
  try {
    const res: any = await http.get('/oem/pool/mac', {
      params: { q: macQuery.value, status: macStatus.value, batch: macBatch.value,
                page: macPage.value, page_size: 20, line: activeLine.value },
    })
    macItems.value = res.items || []
    macTotal.value = res.total || 0
    macCounts.value = res.counts || {}
    macBatches.value = res.batches || []
  } catch (e) {}
}

// 导入结果提示：成功条数 + 按原因归并的未导入统计（不要只报第一条）
function reportImport(res: any, prefix = '导入') {
  if (res.inserted) {
    const shared = res.shared ? `，其中 ${res.shared} 条同时存在于其它产品线号池` : ''
    ElMessage.success(`${prefix}成功 ${res.inserted} 条${shared}`)
  }
  const errs: any[] = res.errors || []
  if (!errs.length) return
  const byReason = new Map<string, number>()
  for (const e of errs) byReason.set(e.reason, (byReason.get(e.reason) || 0) + 1)
  const detail = [...byReason.entries()].map(([r, n]) => `${r}×${n}`).join('；')
  ElMessage.warning(`有 ${res.skipped ?? errs.length} 行未导入：${detail}`)
}

async function importCsv(kind: 'sn' | 'mac', file: File) {
  try {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('line', activeLine.value)
    const res: any = await http.post(`/oem/import/${kind}`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    } as any)
    reportImport(res)
    kind === 'sn' ? loadSn() : loadMac()
  } catch (e: any) {
    ElMessage.error('导入失败: ' + (e?.detail || e?.message || '未知错误'))
  }
  return false   // 阻止 el-upload 自动发请求
}

async function importSelected(kind: 'sn' | 'mac') {
  const filename = kind === 'sn' ? snFile.value : macFile.value
  if (!filename) return
  try {
    const res: any = await http.post('/oem/import-file', { kind, line: activeLine.value, filename })
    reportImport(res)
    await loadFiles(false)
    await loadLines()
    kind === 'sn' ? loadSn() : loadMac()
  } catch (e: any) {
    ElMessage.error('导入失败: ' + (e?.detail || e?.message || '未知错误'))
  }
}

async function importFromDir(kind: 'sn' | 'mac') {
  try {
    const res: any = await http.post('/oem/import-from-dir', { kind, line: activeLine.value })
    reportImport(res, '从目录导入')
    await loadFiles(false)
    await loadLines()
    kind === 'sn' ? loadSn() : loadMac()
  } catch (e: any) {
    ElMessage.error('目录导入失败: ' + (e?.detail || e?.message || '未知错误'))
  }
}

async function loadBindings() {
  try {
    const params: any = { q: bindQuery.value, page: bindPage.value, page_size: 20, line: activeLine.value }
    if (bindRange.value?.length === 2) {
      params.start = bindRange.value[0]
      params.end = bindRange.value[1]
    }
    const res: any = await http.get('/oem/bindings', { params })
    bindings.value = res.items || []
    bindTotal.value = res.total || 0
  } catch (e) {}
}

async function exportCsv() {
  try {
    const blob: any = await http.get('/oem/bindings/export.csv', { params: { line: activeLine.value }, responseType: 'blob' } as any)
    const url = URL.createObjectURL(new Blob([blob], { type: 'text/csv;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'oem_bindings.csv'
    a.click()
    URL.revokeObjectURL(url)
  } catch (e) {
    ElMessage.error('导出失败')
  }
}
</script>

<style scoped>
.oem-view { max-width: 1680px; margin: 0 auto; }
.page-title { font-size: 24px; margin-bottom: 16px; color: var(--text-primary); }
.line-bar { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; margin-bottom: 12px; }
.line-dir { font-size: 12px; color: var(--text-secondary); display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.line-dir code { color: var(--text-primary); background: rgba(255,255,255,0.06); padding: 2px 6px; border-radius: 4px; }
.pool-row { display: flex; gap: 16px; align-items: flex-start; }
.pool-card {
  flex: 1; min-width: 0;
  background-color: var(--bg-card); border-color: var(--border-color);
}
.bind-card { margin-top: 16px; background-color: var(--bg-card); border-color: var(--border-color); }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.filters { display: flex; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
@media (max-width: 1200px) {
  .pool-row { flex-direction: column; }
  .pool-card { width: 100%; }
}
</style>