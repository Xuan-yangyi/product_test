<template>
  <div class="firmware-view">
    <div class="page-header">
      <h2 class="page-title">固件版本管理</h2>
      <div class="toolbar">
        <el-radio-group v-model="line" @change="load">
          <el-radio-button label="SE13">SE13</el-radio-button>
          <el-radio-button label="SM13">SM13</el-radio-button>
        </el-radio-group>
        <el-switch v-model="featureEnabled" active-text="功能开关"
                   @change="toggleFeature" />
        <el-button @click="load">刷新</el-button>
      </div>
    </div>

    <el-alert v-if="state?.warning" :title="state.warning" type="warning"
              show-icon :closable="false" class="mb12" />

    <el-row :gutter="12" class="mb12">
      <el-col :span="8">
        <el-card shadow="never">
          <template #header>TFTP 根（{{ line }}）</template>
          <div class="kv"><span>文件数</span><b>{{ state?.root?.files ?? '-' }}</b></div>
          <div class="kv"><span>烧录文件</span><b>{{ state?.root?.package_files ?? '-' }}</b></div>
          <div class="kv"><span>保留文件</span><b>{{ state?.root?.keep_files ?? '-' }}</b></div>
          <div class="kv"><span>已 apply</span>
            <b>{{ state?.root?.applied?.version || '无' }}</b>
          </div>
          <div class="kv" v-if="state?.root?.applied?.identity">
            <span>apply 身份</span>
            <el-tag size="small" :type="tagType(state.root.applied.identity.level)">
              {{ state.root.applied.identity.level }}
            </el-tag>
          </div>
        </el-card>
      </el-col>
      <el-col :span="16">
        <el-card shadow="never">
          <template #header>烧录配置</template>
          <el-form :inline="true" label-width="110px">
            <el-form-item label="开启烧录">
              <el-switch v-model="cfg.flash_enabled" />
            </el-form-item>
            <el-form-item label="绑定版本">
              <el-select v-model="cfg.version" style="width: 260px" clearable
                         placeholder="选择固件池版本">
                <el-option v-for="p in poolItems" :key="p.version"
                           :value="p.version" :label="p.version"
                           :disabled="p.identity === 'suspect'" />
              </el-select>
            </el-form-item>
            <el-form-item label="允许未验证">
              <el-checkbox v-model="cfg.allow_unverified">attested/unknown 放行</el-checkbox>
            </el-form-item>
            <el-form-item label="原因">
              <el-input v-model="cfg.reason" style="width: 240px"
                        placeholder="attested/unknown 必填" />
            </el-form-item>
            <el-form-item label="操作人">
              <el-input v-model="cfg.operator" style="width: 140px" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="savingCfg" @click="saveConfig">
                保存配置
              </el-button>
              <el-button :loading="cleaning" @click="doClean">清理根目录</el-button>
            </el-form-item>
          </el-form>
          <div class="tip">
            identity=ok 可直接绑定/烧录；attested 需勾选「允许未验证」并填原因（写审计）；
            suspect/unknown 不可直接绑定。
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- 导入：U 盘/SD + dfss 远程 -->
    <el-card shadow="never" class="mb12">
      <template #header>导入固件</template>
      <el-tabs v-model="importTab">
        <el-tab-pane label="U 盘 / SD" name="usb">
          <el-form :inline="true">
            <el-form-item label="设备">
              <el-select v-model="usbDevice" style="width: 320px"
                         placeholder="选择可移动设备" @change="onDeviceChange">
                <el-option v-for="d in devices" :key="d.device"
                           :value="d.device"
                           :label="`${d.device} ${d.label || ''} ${(d.size/1073741824).toFixed(1)}G ${d.fstype||''}`" />
              </el-select>
              <el-button :loading="mounting" @click="mountUsb">挂载(只读)</el-button>
              <el-button :disabled="!mounted" @click="browse">浏览</el-button>
              <el-button :disabled="!mounted" @click="umountUsb">卸载</el-button>
            </el-form-item>
            <el-form-item label="原因">
              <el-input v-model="importReason" style="width: 240px"
                        placeholder="U 盘导入" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :disabled="!selectedFiles.length"
                         :loading="importing" @click="doUsbImport">导入选中</el-button>
            </el-form-item>
          </el-form>
          <el-table :data="files" size="small" max-height="220"
                    @selection-change="onSelect" empty-text="挂载后点「浏览」">
            <el-table-column type="selection" width="45"
                             :selectable="r => !r.is_dir && r.selectable" />
            <el-table-column prop="name" label="文件" min-width="260" />
            <el-table-column label="大小" width="100">
              <template #default="{ row }">{{ row.is_dir ? '-' : (row.size/1048576).toFixed(1) + ' MB' }}</template>
            </el-table-column>
            <el-table-column label="可选" width="80">
              <template #default="{ row }">
                <el-tag size="small" :type="row.is_dir ? 'info' : (row.selectable ? 'success' : 'warning')">
                  {{ row.is_dir ? '目录' : (row.selectable ? '可导入' : '不支持') }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
        <el-tab-pane label="远程 dfss" name="dfss">
          <el-form label-width="90px">
            <el-form-item label="URL">
              <el-input v-model="remoteUrl" style="width: 620px"
                        placeholder="open@sophgo.com:product-test/images/SE13/tftp.tgz" />
            </el-form-item>
            <el-form-item label="服务器">
              <el-select v-model="forceServer" style="width: 220px">
                <el-option :value="3" label="3 · 172.26.166.163" />
                <el-option :value="0" label="0 · 172.26.175.10" />
                <el-option :value="4" label="4 · 106.38.208.114" />
              </el-select>
            </el-form-item>
            <el-form-item label="原因">
              <el-input v-model="importReason" style="width: 420px" />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="importing" @click="startRemote">开始下载</el-button>
            </el-form-item>
          </el-form>
        </el-tab-pane>
      </el-tabs>
      <div v-if="job" class="job-line">
        <el-tag :type="job.state === 'success' ? 'success' : (job.state === 'failed' ? 'danger' : 'warning')">
          {{ job.state }} / {{ job.stage }}
        </el-tag>
        <span class="ml8">
          {{ (job.bytes/1048576).toFixed(1) }} / {{ job.total_bytes ? (job.total_bytes/1048576).toFixed(1) : '?' }} MB
          · {{ (job.speed_bps/1048576).toFixed(2) }} MB/s · {{ job.progress }}%
        </span>
        <el-button v-if="job.state === 'running'" size="small" type="danger"
                   @click="cancelJob">取消</el-button>
        <div v-if="job.error" class="err">{{ job.error }}</div>
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header>固件池（{{ line }}）</template>
      <el-table :data="poolItems" size="small" empty-text="池里还没有固件包">
        <el-table-column prop="version" label="版本" min-width="230" />
        <el-table-column label="大小" width="100">
          <template #default="{ row }">{{ row.size_mb }} MB</template>
        </el-table-column>
        <el-table-column label="身份" width="110">
          <template #default="{ row }">
            <el-tag :type="tagType(row.identity)">{{ row.identity }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="原因" min-width="260">
          <template #default="{ row }">
            <span class="reasons">{{ (row.identity_detail?.reasons || []).join('；') }}</span>
          </template>
        </el-table-column>
        <el-table-column label="已 apply" width="90">
          <template #default="{ row }">
            <el-tag v-if="row.applied" type="success" size="small">是</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="370" fixed="right">
          <template #default="{ row }">
            <el-button size="small" :loading="busy === row.version + ':dry'"
                       @click="dryRun(row)">校验</el-button>
            <el-button v-if="row.identity === 'unknown'" size="small" type="warning"
                       @click="openAttest(row)">可背书</el-button>
            <el-button size="small" type="primary"
                       :disabled="!['ok', 'attested'].includes(row.identity)"
                       :loading="busy === row.version + ':apply'"
                       @click="apply(row)">应用</el-button>
            <el-tooltip :disabled="!isDeleteBlocked(row)"
                        :content="deleteBlockedReason(row)" placement="top">
              <span>
                <el-button size="small" type="danger" text
                           :disabled="isDeleteBlocked(row)"
                           :loading="busy === row.version + ':delete'"
                           @click="removePoolItem(row)">删除</el-button>
              </span>
            </el-tooltip>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card shadow="never" class="mt12">
      <template #header>最近审计</template>
      <el-table :data="logs" size="small">
        <el-table-column prop="id" label="#" width="60" />
        <el-table-column prop="action" label="动作" width="140" />
        <el-table-column prop="status" label="状态" width="90" />
        <el-table-column prop="version" label="版本" min-width="200" />
        <el-table-column prop="operator" label="操作人" width="130" />
        <el-table-column prop="error" label="原因/错误" min-width="220" />
        <el-table-column prop="finished_at" label="时间" width="170" />
      </el-table>
    </el-card>

    <el-dialog v-model="attestVisible" title="背书未验证固件包" width="520px">
      <el-alert type="warning" :closable="false" show-icon
                title="该包没有 fw_version.json，请确认它确实属于目标产品线后再背书。" />
      <el-form label-width="90px" class="mt12">
        <el-form-item label="目标线">
          <b>{{ line }}</b>
        </el-form-item>
        <el-form-item label="版本">
          <b>{{ attestRow?.version }}</b>
        </el-form-item>
        <el-form-item label="原因">
          <el-input v-model="attestForm.reason" type="textarea" :rows="3"
                    placeholder="例如：官方 SE13 包由现场人工确认，无 manifest" />
        </el-form-item>
        <el-form-item label="操作人">
          <el-input v-model="attestForm.operator" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="attestVisible = false">取消</el-button>
        <el-button type="warning" :loading="attesting" @click="submitAttest">
          背书并实测
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import http from '@/api/http'
import { useProductLine } from '@/stores/productLine'

const productLine = useProductLine()
const line = ref(productLine.current.value === 'SM13' ? 'SM13' : 'SE13')
const state = ref<any>(null)
const logs = ref<any[]>([])
const featureEnabled = ref(false)
const busy = ref('')
const cleaning = ref(false)
const savingCfg = ref(false)
const cfg = reactive<any>({
  flash_enabled: false, version: '', allow_unverified: false,
  reason: '', operator: 'operator',
})

const poolItems = computed(() => Object.values(state.value?.pool || {}) as any[])

function tagType(level: string) {
  return level === 'ok' ? 'success'
    : level === 'attested' ? 'warning'
      : level === 'suspect' ? 'danger' : 'info'
}

async function load() {
  try {
    state.value = await http.get('/firmware/state', { params: { line: line.value } } as any)
    cfg.flash_enabled = !!state.value?.config?.flash_enabled
    cfg.version = state.value?.config?.version || ''
    const f: any = await http.get('/firmware/feature', { silent: true } as any)
    featureEnabled.value = !!f?.enabled
    try {
      const lg: any = await http.get('/firmware/logs', { params: { limit: 20 }, silent: true } as any)
      logs.value = lg?.items || []
    } catch { logs.value = [] }
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '读取固件状态失败')
  }
}

async function toggleFeature(v: boolean) {
  try {
    await http.put('/firmware/feature', { enabled: v })
    ElMessage.success(v ? '已开启固件版本管理' : '已关闭固件版本管理')
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '切换失败')
  }
}

async function saveConfig() {
  savingCfg.value = true
  try {
    await http.put('/firmware/config', {
      line: line.value,
      flash_enabled: cfg.flash_enabled,
      version: cfg.version || '',
      verify_work_order_fw: true,
      operator: cfg.operator || '',
      allow_unverified: cfg.allow_unverified,
      reason: cfg.reason || '',
    }, { timeout: 180000 } as any)
    ElMessage.success('固件配置已保存')
    await load()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '保存失败')
  } finally {
    savingCfg.value = false
  }
}

async function dryRun(row: any) {
  busy.value = row.version + ':dry'
  try {
    const r: any = await http.post('/firmware/apply', {
      line: line.value, version: row.version, dry_run: true,
    }, { timeout: 300000 } as any)
    const d = r?.data || r
    ElMessage.success(`校验完成：identity=${d.identity}，md5_ok=${d.md5_ok}`)
    await load()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '校验失败')
  } finally { busy.value = '' }
}

async function apply(row: any) {
  try {
    await ElMessageBox.confirm(
      `将把 ${row.version} 应用到 ${line.value} 的 TFTP 根目录（保留 oem_* 与压缩包）。继续？`,
      '确认真实 apply', { type: 'warning' })
  } catch { return }
  busy.value = row.version + ':apply'
  try {
    const r: any = await http.post('/firmware/apply', {
      line: line.value, version: row.version, dry_run: false,
      operator: cfg.operator || '',
    }, { timeout: 300000 } as any)
    const d = r?.data || r
    ElMessage.success(`apply 成功：identity=${d.identity?.level}，根目录 ${d.after?.files}/${d.after?.package_files}`)
    await load()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || 'apply 失败')
  } finally { busy.value = '' }
}

function isDeleteBlocked(row: any) {
  return !!row?.applied || (!!row?.version && row.version === cfg.version)
}

function deleteBlockedReason(row: any) {
  if (row?.applied) return '该版本已 apply，需先 clean/解除 apply 后才能删除'
  if (row?.version && row.version === cfg.version) {
    return `该版本已被 ${line.value} 绑定，需先解绑/修改配置后才能删除`
  }
  return ''
}

async function removePoolItem(row: any) {
  const shared = [
    ...(row.shared_lines || []),
    ...(row.shared_with || []).map((p: string) => p),
  ]
  const sharedText = shared.length
    ? `\n共享信息：仍被 ${shared.join('；')} 共享（只删除本线路径）`
    : ''
  try {
    await ElMessageBox.confirm(
      `将从 ${line.value} 固件池移除 ${row.version}（${row.size_mb} MB）${sharedText}。\n` +
      '会删除该版本压缩包、meta 与索引行；不影响 TFTP 根、其他版本与 oem_*。继续？',
      '确认删除固件包', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  busy.value = row.version + ':delete'
  try {
    const r: any = await http.delete(
      `/firmware/pool/${encodeURIComponent(line.value)}/${encodeURIComponent(row.version)}`,
      { params: { operator: cfg.operator || '', reason: 'UI 手动删除' } } as any)
    const d = r?.data || r
    const warns = Array.isArray(d?.warnings) ? d.warnings : []
    ElMessage.success(
      `已删除 ${d?.version || row.version}（${d?.removed_bytes ?? 0} 字节，索引行 ${d?.index_removed ?? 0}）` +
      (d?.note ? `；${d.note}` : '') +
      (warns.length ? `；注意：${warns.join('；')}` : ''))
    if (cfg.version === row.version) cfg.version = ''
    await load()
  } catch (e: any) {
    const detail = e?.response?.data?.detail || e?.detail || e?.message || '删除失败'
    ElMessage.error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  } finally { busy.value = '' }
}

async function doClean() {
  try {
    await ElMessageBox.confirm(
      `清理 ${line.value} 的 TFTP 根（关烧录线会删除烧录包，oem_* 永不删除）。继续？`,
      '确认清理', { type: 'warning' })
  } catch { return }
  cleaning.value = true
  try {
    const r: any = await http.post('/firmware/clean', {
      line: line.value, operator: cfg.operator || '',
    }, { timeout: 60000 } as any)
    const d = r?.data || r
    ElMessage.success(`清理完成：${d.before?.files} → ${d.after?.files} 个文件`)
    await load()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '清理失败')
  } finally { cleaning.value = false }
}

const attestVisible = ref(false)
const attesting = ref(false)
const attestRow = ref<any>(null)
const attestForm = reactive({ reason: '', operator: 'operator' })

function openAttest(row: any) {
  attestRow.value = row
  attestForm.reason = ''
  attestVisible.value = true
}

async function submitAttest() {
  if (!attestForm.reason.trim()) {
    ElMessage.warning('请填写背书原因')
    return
  }
  attesting.value = true
  try {
    const r: any = await http.post('/firmware/apply', {
      line: line.value, version: attestRow.value.version, dry_run: true,
      allow_unverified: true, reason: attestForm.reason.trim(),
      operator: attestForm.operator || '',
    }, { timeout: 300000 } as any)
    const d = r?.data || r
    ElMessage.success(`已背书：identity=${d.identity}，md5_ok=${d.md5_ok}`)
    attestVisible.value = false
    await load()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '背书失败')
  } finally { attesting.value = false }
}


// ---- 导入（U 盘/SD + dfss） ----
const importTab = ref('usb')
const devices = ref<any[]>([])
const usbDevice = ref('')
const mounting = ref(false)
const mounted = ref(false)
const files = ref<any[]>([])
const selectedFiles = ref<any[]>([])
const importReason = ref('U 盘导入')
const importing = ref(false)
const remoteUrl = ref('open@sophgo.com:product-test/images/SE13/tftp.tgz')
const forceServer = ref(3)
const job = ref<any>(null)
let jobTimer: any = null

async function loadDevices() {
  try {
    const r: any = await http.get('/firmware/import/devices', { silent: true } as any)
    devices.value = r?.devices || []
  } catch { devices.value = [] }
}

function onDeviceChange() { mounted.value = false; files.value = [] }

async function mountUsb() {
  if (!usbDevice.value) return
  mounting.value = true
  try {
    const r: any = await http.post('/firmware/import/mount',
      { device: usbDevice.value }, { timeout: 60000 } as any)
    mounted.value = true
    ElMessage.success(`已挂载 ${r?.data?.mountpoint || ''}`)
    await browse()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '挂载失败')
  } finally { mounting.value = false }
}

async function browse() {
  try {
    const r: any = await http.get('/firmware/import/files',
      { params: { device: usbDevice.value, path: '/' }, silent: true } as any)
    files.value = r?.items || []
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '浏览失败')
  }
}

async function umountUsb() {
  try {
    await http.post('/firmware/import/umount', { device: usbDevice.value })
    mounted.value = false; files.value = []
    ElMessage.success('已卸载')
  } catch (e: any) { ElMessage.error(e?.detail || e?.message || '卸载失败') }
}

function onSelect(rows: any[]) { selectedFiles.value = rows }

function pollJob(id: string) {
  if (jobTimer) clearInterval(jobTimer)
  jobTimer = setInterval(async () => {
    try {
      const r: any = await http.get(`/firmware/import/jobs/${id}`, { silent: true } as any)
      job.value = r?.data || r
      if (['success', 'failed', 'cancelled'].includes(job.value?.state)) {
        clearInterval(jobTimer); jobTimer = null; importing.value = false
        if (job.value.state === 'success') { ElMessage.success('导入完成'); await load() }
      }
    } catch { /* ignore */ }
  }, 1500)
}

async function doUsbImport() {
  if (!selectedFiles.value.length) return
  importing.value = true
  try {
    const r: any = await http.post('/firmware/import', {
      line: line.value, device: usbDevice.value,
      files: selectedFiles.value.map(f => f.path),
      reason: importReason.value, operator: cfg.operator || '',
    }, { timeout: 60000 } as any)
    pollJob(r?.data?.job_id)
  } catch (e: any) {
    importing.value = false
    ElMessage.error(e?.detail || e?.message || '导入失败')
  }
}

async function startRemote() {
  importing.value = true
  try {
    const r: any = await http.post('/firmware/import/remote', {
      line: line.value, url: remoteUrl.value,
      reason: importReason.value, operator: cfg.operator || '',
      force_server: forceServer.value,
    }, { timeout: 60000 } as any)
    pollJob(r?.data?.job_id)
  } catch (e: any) {
    importing.value = false
    ElMessage.error(e?.detail || e?.message || '启动失败')
  }
}

async function cancelJob() {
  if (!job.value?.job_id) return
  try {
    await http.post(`/firmware/import/jobs/${job.value.job_id}/cancel`)
    ElMessage.success('已取消')
  } catch (e: any) { ElMessage.error(e?.detail || e?.message || '取消失败') }
}

onMounted(() => { load(); loadDevices() })
</script>

<style scoped>
.firmware-view { padding: 16px; }
.page-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.page-title { margin: 0; font-size: 20px; }
.toolbar { display: flex; gap: 12px; align-items: center; }
.mb12 { margin-bottom: 12px; }
.mt12 { margin-top: 12px; }
.kv { display: flex; justify-content: space-between; padding: 4px 0; }
.reasons { color: #909399; font-size: 12px; }
.tip { color: #909399; font-size: 12px; margin-top: 8px; }
</style>
