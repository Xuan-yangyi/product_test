<template>
  <div class="production-view">
    <div class="page-header">
      <h2 class="page-title">生产测试</h2>
      <div class="header-actions">
        <el-tag size="small" type="info">u-boot 烧 OEM → TFTP 升级固件 → 串口验启动 → 接口测试</el-tag>
        <el-button v-if="flow && flow.status === 'running'" type="danger" size="small" @click="abortFlow">
          中止
        </el-button>
      </div>
    </div>

    <div class="layout">
      <!-- 左：准备区 -->
      <el-card shadow="never" class="panel">
        <template #header>工位准备</template>
        <el-form :model="form" label-width="96px" size="small">
          <el-form-item label="产品线">
            <el-select v-model="form.line" style="width: 140px" @change="onLineChange">
              <el-option label="SM13" value="SM13" />
              <el-option label="SE13" value="SE13" />
            </el-select>
            <el-input v-model="form.test_type" style="width: 200px; margin-left: 8px" placeholder="测试类型" />
          </el-form-item>
          <el-form-item label="u-boot IP">
            <el-input v-model="form.uboot_ip" placeholder="TFTP 网用，如 192.168.150.1；留空同系统 IP" />
          </el-form-item>
          <el-form-item label="系统 IP">
            <el-input v-model="form.device_ip" placeholder="SSH/接口测试用，如 192.168.150.1 或 10.80.40.24" />
          </el-form-item>
          <el-form-item label="测试配置">
            <el-select v-model="form.profile" filterable style="width: 100%"
                       placeholder="配置管理中的接口测试模板">
              <el-option v-for="p in profileOptions" :key="p" :label="p" :value="p" />
            </el-select>
          </el-form-item>
          <el-form-item label="SN">
            <el-select v-model="form.sn_id" filterable style="width: 100%" placeholder="从号池选择">
              <el-option v-for="s in snOptions" :key="s.id" :value="s.id">
                <div class="opt-main">{{ s.sn0 }}</div>
                <div class="opt-sub">SN1：{{ s.sn1 }}</div>
              </el-option>
            </el-select>
            <div v-if="selectedSn" class="sel-detail">
              <div>SN0：{{ selectedSn.sn0 }}</div>
              <div>SN1：{{ selectedSn.sn1 }}</div>
            </div>
            <div v-else-if="!snOptions.length" class="tip">
              SM13 号池没有未使用的 SN：请先到「OEM 数据」导入，或到「IDH 工单」拉取
              <el-button size="small" text @click="$router.push('/oem')">去 OEM 数据</el-button>
              <el-button size="small" text @click="$router.push('/idh')">去 IDH 工单</el-button>
              <div v-if="otherLineHint" class="tip" style="margin-top: 4px">{{ otherLineHint }}</div>
            </div>
          </el-form-item>
          <el-form-item label="MAC">
            <el-select v-model="form.mac_id" filterable style="width: 100%" placeholder="从号池选择">
              <el-option v-for="m in macOptions" :key="m.id" :value="m.id">
                <div class="opt-main">{{ m.mac0 }}</div>
                <div class="opt-sub">MAC1：{{ m.mac1 }}</div>
              </el-option>
            </el-select>
            <div v-if="selectedMac" class="sel-detail">
              <div>MAC0：{{ selectedMac.mac0 }}</div>
              <div>MAC1：{{ selectedMac.mac1 }}</div>
            </div>
            <div v-else-if="!macOptions.length" class="tip">
              SM13 号池没有未使用的 MAC：请先到「OEM 数据」导入
              <el-button size="small" text @click="$router.push('/oem')">去 OEM 数据</el-button>
            </div>
          </el-form-item>
          <el-form-item label="号池选号">
            <el-button @click="oemPickVisible = true">打开号池选择（SN/MAC）</el-button>
            <span class="tip">与接口测试同一弹窗：按状态/批次筛选，已使用/占用中的号不可选</span>
          </el-form-item>
          <el-form-item label="固件">
            <el-select v-model="form.firmware" style="width: 100%" placeholder="data/Firmware 下的固件包">
              <el-option v-for="f in firmwareOptions" :key="f.name" :value="f.name">
                <span>{{ f.name }}</span>
                <span style="float: right; color: var(--text-secondary); font-size: 12px">
                  {{ (f.size / 1048576).toFixed(0) }}MB
                  <el-tag v-if="f.verified === true" size="small" type="success">md5 ✓</el-tag>
                  <el-tag v-else-if="f.verified === false" size="small" type="danger">md5 ✗</el-tag>
                  <el-tag v-else size="small" type="info">无清单</el-tag>
                </span>
              </el-option>
            </el-select>
          </el-form-item>
          <el-form-item label="PRODUCT_TYPE">
            <el-input v-model="form.product_type" style="width: 120px" />
            <span class="tip">MODULE_TYPE</span>
            <el-input v-model="form.module_type" style="width: 150px" />
          </el-form-item>
          <el-form-item label="DTS_TYPE">
            <el-input v-model="form.dts_type" style="width: 200px" />
            <span class="tip">测试后恢复</span>
            <el-select v-model="form.restore_dts" filterable allow-create clearable
                       style="width: 220px" placeholder="选择正式 DTS（sm13v1 内存型号）">
              <el-option v-for="d in restoreDtsOptions" :key="d" :label="d" :value="d" />
            </el-select>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="starting" :disabled="flow?.status === 'running'"
                       @click="startFlow">开始生产流程</el-button>
            <el-button @click="loadAll">刷新</el-button>
          </el-form-item>
        </el-form>
        <div class="tip" style="margin-top: 6px">
          串口：SOC {{ cfg?.serial?.soc }} / MCU {{ cfg?.serial?.mcu }}（当前在线：
          {{ (cfg?._serial_ports?.available || []).join(', ') || '无' }}）
        </div>
        <div v-if="flashEta" class="tip" style="margin-top: 4px">
          固件 {{ selectedFwMb }}MB，按实测 {{ flashRate }} MiB/s 预计刷机 {{ flashEta }}（含重启）
        </div>
      </el-card>

      <!-- 右：流程 + 日志 -->
      <div class="right-col">
        <el-card shadow="never" class="panel">
          <template #header>
            <div class="card-head">
              <span>流程状态</span>
              <el-tag size="small" :type="statusType">{{ flow?.status || '未开始' }}</el-tag>
            </div>
          </template>
          <el-steps :active="activeStep" finish-status="success" align-center>
            <el-step title="准备" :description="stepDesc('prepare')" />
            <el-step title="u-boot" :description="stepDesc('uboot')" />
            <el-step title="启动检测" :description="stepDesc('booting')" />
            <el-step title="接口测试" :description="stepDesc('testing')" />
            <el-step title="恢复 DTS" :description="stepDesc('restore_dts')" />
            <el-step title="完成" :description="stepDesc('done')" />
          </el-steps>
          <el-alert v-if="flow?.error" :title="flow.error" type="error" :closable="false" style="margin-top: 12px" />
          <div v-if="flow?.md5" class="md5-line">
            固件 md5：{{ flow.md5.firmware || '-' }}
            <el-tag size="small" :type="flow.md5.ok ? 'success' : 'danger'">
              {{ flow.md5.ok ? '校验通过' : '校验失败' }}
            </el-tag>
            <span class="tip" style="margin-left: 8px">OEM md5：{{ flow.md5.oem || '-' }}</span>
          </div>
        </el-card>

        <el-card v-if="testInfo" shadow="never" class="panel">
          <template #header>
            <div class="card-head">
              <span>接口测试进度</span>
              <div class="test-head-actions">
                <el-tag size="small" :type="testTagType">{{ testStatusText }}</el-tag>
                <el-button size="small" type="primary" link @click="openTestDetail">查看详情</el-button>
              </div>
            </div>
          </template>
          <TestProgress
            :current="testInfo.current_step || 0"
            :total="testInfo.total_steps || 0"
            :steps="testInfo.steps || []"
            :status="testInfo.status || 'pending'"
          />
          <div class="tip">测试 ID：{{ testInfo.test_id }}</div>
        </el-card>

        <el-card shadow="never" class="panel log-panel">
          <template #header>
            <div class="card-head">
              <span>实时日志</span>
              <span class="tip">{{ flow?.flow_id || '' }}</span>
            </div>
          </template>
          <pre class="log">{{ (flow?.logs || []).join('\n') || '尚无日志' }}</pre>
        </el-card>
      </div>
    </div>

    <OemBurnDialog v-model="oemPickVisible" mode="select" :device-ip="form.device_ip"
                   :default-product-type="form.product_type" :default-module-type="form.module_type"
                   :default-dts-type="form.dts_type" @select="onOemPick" />

    <!-- 流程结束弹窗：成功给出绑定 SN/MAC 并提示换板，失败指出卡在哪个阶段 -->
    <el-dialog v-model="doneDialog.visible" width="480px" :close-on-click-modal="false"
               :show-close="false">
      <template #header>
        <div class="done-head" :class="doneDialog.ok ? 'ok' : 'bad'">
          {{ doneDialog.ok ? '测试完成' : '测试失败' }}
        </div>
      </template>
      <div v-if="doneDialog.ok" class="done-body">
        <div class="done-row">SN0：<b>{{ doneDialog.sn0 || '-' }}</b></div>
        <div v-if="doneDialog.sn1" class="done-row">SN1：{{ doneDialog.sn1 }}</div>
        <div class="done-row">MAC0：<b>{{ doneDialog.mac0 || '-' }}</b></div>
        <div v-if="doneDialog.mac1" class="done-row">MAC1：{{ doneDialog.mac1 }}</div>
        <div class="done-tip">已绑定上述 SN/MAC。请更换下一台设备，重新选择 SN/MAC 后开始测试。</div>
      </div>
      <div v-else class="done-body">
        <div class="done-row">失败阶段：<b>{{ doneDialog.stageLabel }}</b></div>
        <div v-if="doneDialog.error" class="done-row done-err">{{ doneDialog.error }}</div>
        <div class="done-tip">请查看对应阶段日志后重试；设备可能已停在产测 DTS，必要时先恢复 DTS。</div>
      </div>
      <template #footer>
        <el-button type="primary" @click="doneDialog.visible = false">知道了</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
defineOptions({ name: 'ProductionTestView' })
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import http from '@/api/http'
import OemBurnDialog from '@/components/OemBurnDialog.vue'
import TestProgress from '@/components/TestProgress.vue'

const router = useRouter()

const cfg = ref<any>(null)
const firmwareOptions = ref<any[]>([])
const snOptions = ref<any[]>([])
const macOptions = ref<any[]>([])
const otherLineHint = ref('')
const restoreDtsOptions = ref<string[]>([])
const profileOptions = ref<string[]>([])
const oemPickVisible = ref(false)
const pickedSn = ref<any>(null)
const pickedMac = ref<any>(null)
const flow = ref<any>(null)
const testInfo = ref<any>(null)
const starting = ref(false)
let pollTimer: number | undefined
let lastFlowStatus = ''   // 用于只在流程状态「刚刚变化」时弹一次结束弹窗

// 流程结束弹窗
const STAGE_LABEL: Record<string, string> = {
  prepare: '准备（选号/校验固件）',
  uboot: 'u-boot 烧录 OEM / TFTP 刷机',
  booting: '启动检测（等 login）',
  testing: '接口测试',
  restore_dts: '恢复正式 DTS',
}
const doneDialog = reactive({
  visible: false, ok: false, sn0: '', sn1: '', mac0: '', mac1: '',
  stageLabel: '', error: '',
})

function showDoneDialog(status: string) {
  const p = flow.value?.params || {}
  const failed = (flow.value?.steps || []).find((s: any) => s.status === 'failed')
  const stage = failed?.name || flow.value?.step || ''
  doneDialog.ok = status === 'done'
  doneDialog.sn0 = p.sn0 || selectedSn.value?.sn0 || ''
  doneDialog.sn1 = p.sn1 || selectedSn.value?.sn1 || ''
  doneDialog.mac0 = p.mac0 || selectedMac.value?.mac0 || ''
  doneDialog.mac1 = p.mac1 || selectedMac.value?.mac1 || ''
  doneDialog.stageLabel = STAGE_LABEL[stage] || stage || '-'
  doneDialog.error = flow.value?.error || ''
  doneDialog.visible = true
}

const LINE_DEFAULTS: Record<string, any> = {
  // SM13：产测用专用 dts（sm13f1_8G）烧 OEM，测试通过后再切回设备正式 dts；
  // 刷机后系统 eth1 固定 192.168.150.1（u-boot 与 Linux 共用这个地址）
  SM13: { test_type: 'sm13_interface_test', product_type: '0x16', module_type: 'S64-N3-83-10',
          dts_type: 'cv84x6_sm13f1_8G', restore_dts: 'cv84x6_sm13v1_32G',
          product: 'SM13', chip: 'CV84X6', device_ip: '192.168.150.1', uboot_ip: '192.168.150.1' },
  SE13: { test_type: 'se13_interface_test', product_type: '0x01', module_type: 'S64-A0-A3-10',
          dts_type: 'cv84x6_se13v1_32G', restore_dts: '',
          product: 'SE13', chip: 'CV84X6', device_ip: '' },
}

const form = reactive<any>({
  line: 'SM13', test_type: '', product_type: '', module_type: '', dts_type: '', restore_dts: '',
  product: '', chip: 'BM1688', hw_version: 'V1',
  sn_id: null, mac_id: null, device_ip: '', uboot_ip: '', firmware: '', profile: '',
})

const statusType = computed(() => {
  const s = flow.value?.status
  return s === 'done' ? 'success' : s === 'failed' ? 'danger' : s === 'running' ? 'warning' : 'info'
})

// 接口测试进度卡片：状态文案与颜色，和接口测试详情页保持一致口径
const TEST_STATUS_TEXT: Record<string, string> = {
  pending: '待开始', running: '测试中', paused: '已暂停',
  completed: '已完成', failed: '失败', stopped: '已停止',
}
const testStatusText = computed(() =>
  TEST_STATUS_TEXT[testInfo.value?.status || ''] || testInfo.value?.status || '-')
const testTagType = computed(() => {
  const s = testInfo.value?.status
  return s === 'completed' ? 'success' : (s === 'failed' || s === 'stopped') ? 'danger'
    : s === 'running' ? 'warning' : 'info'
})

// 详情页就是普通接口测试的「测试执行」页；新开标签，避免离开生产流程页
function openTestDetail() {
  const id = testInfo.value?.test_id
  if (!id) return
  const href = router.resolve({ name: 'test-run', params: { id } }).href
  window.open(href, '_blank')
}

// 选中的 SN/MAC 分两行显示（SN0/SN1、MAC0/MAC1）
const selectedSn = computed(() =>
  (pickedSn.value && pickedSn.value.id === form.sn_id) ? pickedSn.value
    : (snOptions.value.find((s: any) => s.id === form.sn_id) || null))
const selectedMac = computed(() =>
  (pickedMac.value && pickedMac.value.id === form.mac_id) ? pickedMac.value
    : (macOptions.value.find((m: any) => m.id === form.mac_id) || null))

function onOemPick(payload: any) {
  pickedSn.value = payload?.sn || null
  pickedMac.value = payload?.mac || null
  form.sn_id = payload?.sn?.id ?? null
  form.mac_id = payload?.mac?.id ?? null
  if (payload?.product_type) form.product_type = payload.product_type
  if (payload?.module_type) form.module_type = payload.module_type
  if (payload?.dts_type && !form.dts_type) form.dts_type = payload.dts_type
  if (payload?.sn) ElMessage.success(`已选择 SN ${payload.sn.sn0} / MAC ${payload.mac?.mac0 || '-'}`)
}

// 刷机耗时预估：TFTP 实测约 3.7 MiB/s（49.5MB/12.8s），再加重启与写盘余量
const flashRate = computed(() => Number(cfg.value?.tftp?.rate_mibps || 3.7))
const selectedFwMb = computed(() => {
  const f = firmwareOptions.value.find((x: any) => x.name === form.firmware)
  return f?.size ? Math.round(f.size / 1048576) : 0
})
const flashEta = computed(() => {
  if (!selectedFwMb.value) return ''
  const sec = selectedFwMb.value / flashRate.value
  return `约 ${Math.max(1, Math.ceil(sec / 60) + 1)} 分钟`
})

const activeStep = computed(() => {
  const map: Record<string, number> = { prepare: 0, uboot: 1, booting: 2, testing: 3, restore_dts: 4, done: 6 }
  return map[flow.value?.step || ''] ?? 0
})

function stepDesc(name: string) {
  const st = (flow.value?.steps || []).find((s: any) => s.name === name)
  return st ? (st.status === 'done' ? '完成' : st.status === 'failed' ? '失败' : '进行中') : ''
}

function onLineChange(line: string) {
  Object.assign(form, LINE_DEFAULTS[line] || {})
  // 换产品线必须清掉已选号，否则会拿别的线的号去跑
  form.sn_id = null
  form.mac_id = null
  pickedSn.value = null
  pickedMac.value = null
  loadPool()
}

async function loadAll() {
  // 号池优先：固件列表/配置稍慢也不能挡着 SN/MAC 选择
  await loadPool()
  try {
    cfg.value = await http.get('/production/config', { silent: true } as any)
  } catch (e: any) { /* 忽略 */ }
  try {
    const pr: any = await http.get('/config/profiles', { silent: true } as any)
    profileOptions.value = (pr?.profiles || []).map((p: any) => p.name).filter((n: string) => n.includes('SM13'))
    if (!form.profile && profileOptions.value.length) form.profile = profileOptions.value[0]
  } catch (e: any) { /* 忽略 */ }
  try {
    // 恢复 DTS 的可选项：sm13f1 是产测 dts，sm13v1 是正式设备 dts（16/24/32/64G）
    const rules: any = await http.get('/oem/rules', { silent: true } as any)
    const groups = rules?.dts_groups || {}
    restoreDtsOptions.value = [...(groups.sm13v1 || []), ...(groups.sm13v2 || [])]
  } catch (e: any) { /* 忽略 */ }
  try {
    const fw: any = await http.get('/production/firmware', { silent: true } as any)
    firmwareOptions.value = fw?.items || []
    if (!form.firmware) {
      const def = firmwareOptions.value.find((f: any) => f.default)
      form.firmware = def?.name || firmwareOptions.value[0]?.name || ''
    }
  } catch (e: any) { /* 忽略 */ }
}

async function loadPool() {
  try {
    const sn: any = await http.get(`/oem/pool/sn?line=${form.line}&status=unused&page_size=200`, { silent: true } as any)
    snOptions.value = sn?.items || []
  } catch { snOptions.value = [] }
  try {
    const mac: any = await http.get(`/oem/pool/mac?line=${form.line}&status=unused&page_size=200`, { silent: true } as any)
    macOptions.value = mac?.items || []
  } catch { macOptions.value = [] }

  // 号池按产品线隔离：号导到了别的线（常见是 SE13）时，这里给出可解释的提示
  otherLineHint.value = ''
  if (!snOptions.value.length) {
    try {
      const st: any = await http.get('/oem/lines', { silent: true } as any)
      const lines = st?.lines || {}
      const parts = Object.entries(lines)
        .filter(([l, info]: any) => l !== form.line && (info?.sn_counts?.unused || 0) > 0)
        .map(([l, info]: any) => `${l} ${info.sn_counts.unused} 个`)
      if (parts.length) {
        otherLineHint.value = `其他产品线还有未使用号：${parts.join('，')}。号池按产品线隔离，需在 OEM 数据页把产品线切到 SM13 后重新导入`
      }
    } catch { /* 忽略 */ }
  }
}

async function startFlow() {
  if (!form.device_ip) { ElMessage.warning('请填写工位设备 IP'); return }
  if (!form.sn_id || !form.mac_id) { ElMessage.warning('请选择 SN 与 MAC'); return }
  starting.value = true
  try {
    const res: any = await http.post('/production/flow', { ...form, server_ip: '' }, { timeout: 30000 } as any)
    flow.value = res?.data || null
    testInfo.value = null        // 新流程：清掉上一次的接口测试进度
    lastFlowStatus = ''          // 新流程：允许结束时再弹一次
    ElMessage.success('流程已启动')
    startPolling()
  } catch (e: any) {
    ElMessage.error(e?.message || '启动失败')
  } finally {
    starting.value = false
  }
}

async function abortFlow() {
  if (!flow.value) return
  try {
    await http.post(`/production/flow/${flow.value.flow_id}/abort`, {})
    ElMessage.info('已请求中止')
  } catch (e: any) { ElMessage.error(e?.message || '中止失败') }
}

function startPolling() {
  stopPolling()
  pollTimer = window.setInterval(loadFlow, 3000)
}

async function loadFlow() {
  if (!flow.value?.flow_id) return
  try {
    flow.value = await http.get(`/production/flow/${flow.value.flow_id}`, { silent: true } as any)
    // 状态刚变成终态时弹一次结束弹窗（成功给 SN/MAC，失败给阶段）
    const st = flow.value?.status || ''
    if (st !== lastFlowStatus) {
      if (st === 'done' || st === 'failed' || st === 'aborted') showDoneDialog(st)
      lastFlowStatus = st
    }
    await loadTestInfo()
    if (flow.value?.status !== 'running') stopPolling()
  } catch (e: any) {
    // 后端重启/流程丢失（404）时要停下来，否则轮询永不结束、开始按钮一直禁用
    const code = e?.response?.status
    if (code === 404) {
      stopPolling()
      ElMessage.warning('流程已不存在（平台可能重启过），请重新开始')
      flow.value = { ...(flow.value || {}), status: 'unknown' }
    }
  }
}

// 生产流跑到「接口测试」后，flow 里带上 test_id；同步拉一次详情用于进度卡片。
// 失败只影响这张卡片，绝不能影响流程轮询本身。
async function loadTestInfo() {
  const id = flow.value?.test_id
  if (!id) return
  try {
    testInfo.value = await http.get(`/tests/${id}`, { silent: true } as any)
  } catch {
    // 后端重启后内存里的测试已不存在（404），保留上一次进度，卡片仍可打开详情页
    if (!testInfo.value) testInfo.value = { test_id: id, status: 'pending', current_step: 0,
      total_steps: 0, steps: [] }
  }
}

function stopPolling() {
  if (pollTimer) { window.clearInterval(pollTimer); pollTimer = undefined }
}

onMounted(() => {
  Object.assign(form, LINE_DEFAULTS[form.line])
  loadAll()
})

onBeforeUnmount(stopPolling)
</script>

<style scoped>
.production-view { padding: 16px; }
.page-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.page-title { margin: 0; font-size: 18px; }
.header-actions { display: flex; align-items: center; gap: 8px; }
.layout { display: grid; grid-template-columns: 420px 1fr; gap: 12px; align-items: start; }
.right-col { display: flex; flex-direction: column; gap: 12px; }
.card-head { display: flex; align-items: center; justify-content: space-between; }
.tip { color: var(--text-secondary); font-size: 12px; margin-left: 6px; }
.opt-main { line-height: 1.5; }
.opt-sub { line-height: 1.2; font-size: 12px; color: var(--text-secondary); }
.sel-detail { margin-top: 4px; font-size: 12px; color: var(--text-secondary); line-height: 1.7; }
.md5-line { margin-top: 12px; font-size: 12px; color: var(--text-secondary); }
.test-head-actions { display: flex; align-items: center; gap: 10px; }
.done-head { font-size: 16px; font-weight: 600; }
.done-head.ok { color: #67c23a; }
.done-head.bad { color: #f56c6c; }
.done-body { font-size: 14px; line-height: 1.9; }
.done-row { color: var(--text-primary); }
.done-err { color: #f56c6c; word-break: break-all; }
.done-tip { margin-top: 10px; font-size: 12px; color: var(--text-secondary); }
.log-panel .log {
  max-height: 420px; overflow: auto; margin: 0; font-size: 12px;
  line-height: 1.5; white-space: pre-wrap; word-break: break-all;
  background: var(--bg-secondary); padding: 10px; border-radius: 4px;
}
</style>
