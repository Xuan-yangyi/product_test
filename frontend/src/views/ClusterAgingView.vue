<template>
  <div class="cluster-view">
    <h2 class="page-title">老化测试</h2>

    <!-- IP 段扫描 -->
    <el-card shadow="never" class="section-card">
      <template #header>IP 段扫描</template>
      <el-form :inline="true">
        <el-form-item label="起始 IP">
          <el-input v-model="scanForm.startIp" placeholder="10.80.40.1" style="width: 150px" />
        </el-form-item>
        <el-form-item label="结束 IP">
          <el-input v-model="scanForm.endIp" placeholder="10.80.40.254" style="width: 150px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="scanIPs" :loading="scanning">
            <el-icon><Search /></el-icon> 扫描设备
          </el-button>
        </el-form-item>
      </el-form>
      <div class="scan-hint">扫描局域网内的设备（通过 ping 检测在线状态）</div>
    </el-card>

    <!-- 发现的设备 -->
    <el-card shadow="never" class="section-card" v-if="discoveredDevices.length">
      <template #header>
        <span>发现设备 ({{ discoveredDevices.length }} 台)</span>
        <el-button size="small" type="primary" @click="selectAll">全选</el-button>
      </template>
      <el-table
        :data="discoveredDevices"
        ref="deviceTableRef"
        @selection-change="handleSelect"
        size="small"
      >
        <el-table-column type="selection" width="50" />
        <el-table-column prop="ip" label="IP 地址" width="150" />
        <el-table-column label="设备类型" min-width="200">
          <template #default="{ row }">
            <template v-if="row.chip_model">
              <el-tag type="warning" size="small">{{ row.device_type || '其他' }}</el-tag>
              <span class="chip-info">{{ row.chip_model }}</span>
              <span v-if="row.module_type" class="module-info">{{ row.module_type }}</span>
              <span v-if="row.ddr_capacity" class="ddr-info">{{ row.ddr_capacity }}</span>
            </template>
            <span v-else class="text-muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="SDK 版本" width="100">
          <template #default="{ row }">
            <span v-if="row.sdk_version" class="sdk-info">{{ row.sdk_version }}</span>
            <span v-else class="text-muted">-</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag type="success" size="small">在线</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 老化参数 -->
    <el-card shadow="never" class="section-card" v-if="selectedDevices.length">
      <template #header>老化参数 (已选 {{ selectedDevices.length }} 台设备)</template>
      <el-form :inline="true">
        <!-- SE13 / SM13: 按老化时间 -->
        <template v-if="isCv84x6Line">
          <el-form-item label="老化时间">
            <el-input-number v-model="clusterParams.agingValue" :min="1" :max="99999" />
            <el-select v-model="clusterParams.agingUnit" style="width: 90px; margin-left: 8px">
              <el-option label="分钟" value="min" />
              <el-option label="小时" value="hour" />
            </el-select>
          </el-form-item>
        </template>
        <!-- Athena2(SE9/EVB): 按循环/重启次数 -->
        <template v-else>
          <el-form-item label="循环次数">
            <el-input-number v-model="clusterParams.loop" :min="0" :max="9999" />
          </el-form-item>
          <el-form-item label="重启次数">
            <el-input-number v-model="clusterParams.reboot" :min="0" :max="999" />
          </el-form-item>
        </template>
        <el-form-item label="写入OEM">
          <el-switch v-model="clusterParams.writeOem" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" size="large" @click="startCluster" :loading="starting">
            开始老化测试
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 集群运行状态 -->
    <el-card
      shadow="never"
      class="section-card"
      v-for="cluster in activeClusters"
      :key="cluster.clusterId"
    >
      <template #header>
        <div class="cluster-card-header">
          <span class="cluster-card-title">测试状态</span>
          <el-tag size="small" type="info" style="margin-left: 8px">{{ cluster.clusterId }}</el-tag>
          <el-tag :type="statusTagType(cluster.status)" style="margin-left: 8px">{{ statusText(cluster.status) }}</el-tag>
          <span class="summary-text">
            {{ cluster.summary.completed }}/{{ cluster.summary.total }} 完成
            <span v-if="cluster.summary.failed">, {{ cluster.summary.failed }} 失败</span>
          </span>
          <el-button
            v-if="cluster.status === 'interrupted'"
            size="small"
            type="success"
            @click="resumeCluster(cluster.clusterId)"
            :loading="cluster._resuming"
            style="float: right; margin-right: 8px"
          >
            <el-icon><Refresh /></el-icon> 恢复监控
          </el-button>
          <el-button
            v-if="cluster.status === 'completed' || cluster.status === 'failed' || cluster.status === 'stopped'"
            size="small"
            type="warning"
            plain
            :loading="cluster._reaging"
            @click="reageCluster(cluster)"
            style="float: right; margin-right: 8px"
          >
            <el-icon><RefreshRight /></el-icon> 重新老化
          </el-button>
          <el-button
            v-if="cluster.status === 'completed' || cluster.status === 'failed'"
            size="small"
            type="danger"
            plain
            @click="dismissCluster(cluster.clusterId)"
            style="float: right; margin-right: 8px"
          >
            <el-icon><Delete /></el-icon> 清除
          </el-button>
          <el-button size="small" @click="refreshSingleCluster(cluster)" style="float: right">
            <el-icon><Refresh /></el-icon> 刷新
          </el-button>
        </div>
      </template>
      <div class="cluster-grid">
        <el-card
          v-for="node in cluster.nodes"
          :key="node.test_id"
          class="node-card"
          :class="node.status"
          shadow="hover"
          @click="viewNodeDetail(node)"
        >
          <div class="node-header">
            <span class="node-ip">{{ node.device_ip }}</span>
            <el-tag :type="nodeTagType(node.status)" size="small">{{ nodeStatusText(node.status) }}</el-tag>
          </div>
          <div class="node-sns">
            <div>SN：{{ node.serial_number || node.params?.sn || '-' }}</div>
            <div>DEVICE_SN：{{ node.device_sn || node.params?.device_sn || '-' }}</div>
          </div>
          <div class="node-body">
            <div class="node-error" v-if="node.error_message">
              <el-tooltip :content="node.error_message" placement="top">
                <el-tag type="danger" size="small" effect="dark">启动失败</el-tag>
              </el-tooltip>
            </div>
            <div class="node-temp" v-if="node.currentTemp">
              🌡️ {{ node.currentTemp }}°C
            </div>
            <div class="node-step" v-if="node.current_step">
              <el-progress
                :percentage="Math.round((node.current_step / (node.total_steps || 1)) * 100)"
                :stroke-width="6"
                :color="node.status === 'failed' ? '#f56c6c' : '#409eff'"
              />
              <span class="step-text">步骤 {{ node.current_step }}/{{ node.total_steps }}</span>
            </div>
            <div class="node-upload" v-if="uploadInfo(node)">
              <el-progress
                :percentage="uploadInfo(node)!.percent"
                :stroke-width="8"
                :status="uploadInfo(node)!.phase === 'done' ? 'success' : undefined"
              />
              <span class="upload-text">{{ uploadText(node) }}</span>
            </div>
          </div>
          <div class="node-actions">
            <el-button size="small" text type="success" @click.stop="openAgingAi(node)">
              AI分析
            </el-button>
            <el-button size="small" text type="primary" @click.stop="openShell(node)">
              Shell
            </el-button>
            <el-button size="small" text type="primary" @click.stop="openSsh(node)">
              命令
            </el-button>
            <el-button
              v-if="['completed','failed','stopped'].includes(node.status)"
              size="small" text type="warning"
              @click.stop="reageNode(cluster, node)"
            >重新老化</el-button>
          </div>
        </el-card>
      </div>
    </el-card>

    <!-- 节点详情弹窗 -->
    <el-dialog
      v-model="detailVisible"
      :title="'节点详情: ' + selectedNode?.device_ip"
      width="85%"
      destroy-on-close
    >
      <el-tabs v-model="activeTab" v-if="selectedNode">
        <el-tab-pane label="老化日志" name="log">
          <LogViewer :logs="nodeLogs" />
        </el-tab-pane>
        <el-tab-pane label="系统日志" name="syslog">
          <LogViewer :logs="nodeSyslogs" />
        </el-tab-pane>
        <el-tab-pane label="温度曲线" name="temp">
          <TempChart :data="temperatureData" />
        </el-tab-pane>
        <el-tab-pane v-if="!isCv84x6Line" label="每轮时间分布" name="timing">
          <LoopTimingChart :data="loopTimingData" :summary="loopTimingSummary" />
        </el-tab-pane>
        <el-tab-pane label="模块日志" name="moduleLog">
          <div class="module-toolbar">
            <el-select v-model="selectedModule" placeholder="选择模块" @change="onModuleChange" size="small" style="width: 200px">
              <el-option v-for="m in moduleNames" :key="m.value" :label="m.label" :value="m.value" />
            </el-select>
            <span class="module-hint" v-if="moduleLogCount > 0">共 {{ moduleLogCount }} 行</span>
          </div>
          <LogViewer :logs="moduleLogs" />
        </el-tab-pane>
        <el-tab-pane label="AI 分析" name="ai">
          <AiChat ref="aiChatRef" :test-id="selectedNode?.test_id" />
        </el-tab-pane>
      </el-tabs>
    </el-dialog>

    <!-- 节点 SSH 命令控制台 -->
    <el-dialog v-model="ssh.visible" :title="'SSH 控制台: ' + ssh.ip" width="80%"
               destroy-on-close>
      <div class="ssh-head">
        <span>IP：{{ ssh.ip }}</span>
        <span>账号：linaro</span>
        <span v-if="ssh.model">产品：{{ ssh.model }}</span>
        <span v-if="ssh.deviceSn">DEVICE_SN：{{ ssh.deviceSn }}</span>
        <span v-if="ssh.statusText" class="text-muted">{{ ssh.statusText }}</span>
      </div>
      <div class="ssh-quick">
        <el-button v-for="q in SSH_QUICK" :key="q.label" size="small"
                   :disabled="ssh.running" @click="runSsh(q.command)">
          {{ q.label }}
        </el-button>
      </div>
      <div class="ssh-input">
        <el-input v-model="ssh.command" placeholder="输入命令（如 bm_version，≤512 字符）"
                  :disabled="ssh.running" @keyup.enter="runSsh()" />
        <el-input-number v-model="ssh.timeout" :min="1" :max="60" size="small"
                         style="width: 120px" />
        <el-button type="primary" :loading="ssh.running" @click="runSsh()">执行</el-button>
        <el-button size="small" @click="ssh.outputs = []">清空输出</el-button>
      </div>
      <div class="ssh-output">
        <div v-for="(o, i) in ssh.outputs" :key="i" class="ssh-block">
          <div class="ssh-cmdline">$ {{ o.command }}
            <span class="text-muted">（{{ o.durationMs }}ms，退出码 {{ o.exitCode }}）</span>
          </div>
          <pre v-if="o.stdout" class="ssh-stdout">{{ o.stdout }}</pre>
          <pre v-if="o.stderr" class="ssh-stderr">[stderr] {{ o.stderr }}</pre>
          <div v-if="o.error" class="ssh-error">{{ o.error }}</div>
        </div>
        <el-empty v-if="!ssh.outputs.length" description="暂无输出" :image-size="60" />
      </div>
    </el-dialog>

    <!-- 节点交互式 SSH Shell（WebSocket PTY） -->
    <el-dialog v-model="shell.visible" :title="'SSH Shell: ' + shell.ip" width="85%"
               top="5vh" destroy-on-close @closed="closeShell">
      <div class="shell-head">
        <span>IP：{{ shell.ip }}</span>
        <span>账号：linaro</span>
        <span v-if="shell.deviceSn">DEVICE_SN：{{ shell.deviceSn }}</span>
        <span class="text-muted">{{ shell.status }}</span>
        <el-button size="small" text type="primary" @click="clearShell">清屏</el-button>
        <el-button size="small" text @click="closeShell">断开</el-button>
      </div>
      <div ref="shellHost" class="shell-host"></div>
    </el-dialog>

    <!-- 老化 AI 分析 -->
    <el-dialog v-model="agingAi.visible" :title="'AI 老化分析: ' + (agingAi.ip || '')"
               width="82%" top="6vh" destroy-on-close>
      <div class="ai-head">
        <el-tag v-if="agingAi.level" size="small" :type="agingAiTagType">{{ agingAi.level }}</el-tag>
        <span v-if="agingAi.aiUsed" class="text-muted">规则分析 + AI 解读</span>
        <span v-else-if="agingAi.aiError" class="text-muted">{{ agingAi.aiError }}</span>
        <span v-if="agingAi.loading" class="text-muted">正在分析…</span>
      </div>
      <el-alert v-if="agingAi.error" :title="agingAi.error" type="error" :closable="false" />
      <div v-if="agingAi.report" class="ai-report markdown-body"
           v-html="agingAiReportHtml"></div>
      <template v-if="agingAi.aiReport">
        <h4 class="ai-subtitle">AI 解读</h4>
        <div class="ai-report markdown-body" v-html="agingAiNarrativeHtml"></div>
      </template>
      <template #footer>
        <el-button @click="agingAi.visible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
defineOptions({ name: 'ClusterAgingView' })
import { ref, reactive, computed, watch, onMounted, onActivated, onUnmounted, nextTick } from 'vue'
import { ElMessage } from 'element-plus'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { Search, Refresh, RefreshRight, Delete } from '@element-plus/icons-vue'
import LogViewer from '@/components/LogViewer.vue'
import TempChart from '@/components/TempChart.vue'
import LoopTimingChart from '@/components/LoopTimingChart.vue'
import AiChat from '@/components/AiChat.vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import http from '@/api/http'
import { useProductLine } from '@/stores/productLine'

const scanForm = reactive({ startIp: '10.80.40.1', endIp: '10.80.40.254' })
const scanning = ref(false)
const starting = ref(false)
const refreshing = ref(false)
const resuming = ref(false)
const discoveredDevices = ref<any[]>([])
const selectedDevices = ref<any[]>([])
const deviceTableRef = ref()

const clusterParams = reactive({ loop: 1, reboot: 0, writeOem: false, agingValue: 24, agingUnit: 'hour' })

// 产品线：X2(SE13) / SM13 按老化时间（同为 cv84x6），Athena2(SE9/EVB) 按循环/重启次数
const { current: currentLine, config: plConfig } = useProductLine()
const isCv84x6Line = computed(() => currentLine.value === 'X2' || currentLine.value === 'SM13')

// 多集群支持
interface ActiveCluster {
  clusterId: string
  testType: string
  status: string
  nodes: any[]
  summary: { total: number; completed: number; failed: number; running: number }
  _resuming?: boolean
}
const activeClusters = ref<ActiveCluster[]>([])

const detailVisible = ref(false)
const selectedNode = ref<any>(null)
const activeTab = ref('log')
const nodeLogs = ref<any[]>([])
const nodeSyslogs = ref<any[]>([])
const temperatureData = ref<any[]>([])
const loopTimingData = ref<any[]>([])
const loopTimingSummary = ref<any>(null)

// AI 分析
const aiChatRef = ref()

// 模块日志
const moduleNames = [
  { value: 'cpu', label: 'CPU' },
  { value: 'dpu', label: 'DPU' },
  { value: 'jpu', label: 'JPU' },
  { value: 'tpu', label: 'TPU' },
  { value: 'vpss_convertto', label: 'VPSS ConvertTo' },
  { value: 'vpss_csc', label: 'VPSS CSC' },
  { value: 'vpu_dec', label: 'VPU Dec' },
  { value: 'vpu_enc', label: 'VPU Enc' },
]
const selectedModule = ref('')
const moduleLogs = ref<any[]>([])
const moduleLogCount = ref(0)

let refreshTimer: any = null
let detailRefreshTimer: any = null

onMounted(async () => {
  await loadExistingClusters()
})

// keep-alive 再次进入时刷新，避免看不到新创建的老化任务
onActivated(async () => {
  await loadExistingClusters()
})

onUnmounted(() => {
  if (refreshTimer) clearInterval(refreshTimer)
  if (detailRefreshTimer) clearInterval(detailRefreshTimer)
})

// 节点详情弹窗打开时自动刷新日志，关闭时停止
watch(detailVisible, (visible) => {
  if (visible) {
    detailRefreshTimer = setInterval(refreshNodeDetail, 3000)
  } else {
    if (detailRefreshTimer) clearInterval(detailRefreshTimer)
    detailRefreshTimer = null
  }
})

// 切换 tab 时刷新对应数据
watch(activeTab, (tab) => {
  if (!selectedNode.value) return
  if (tab === 'log') {
    fetchNodeLogs(selectedNode.value.test_id)
  } else if (tab === 'syslog') {
    fetchNodeSyslog(selectedNode.value.test_id)
  } else if (tab === 'temp') {
    fetchNodeTemperature(selectedNode.value.test_id)
  } else if (tab === 'timing') {
    fetchNodeLoopTiming(selectedNode.value.test_id)
  } else if (tab === 'moduleLog') {
    fetchModuleLog()
  } else if (tab === 'ai') {
    // AI 分析 tab，组件自身处理
  }
})

async function loadExistingClusters() {
  try {
    const res = await http.get('/tests/cluster')
    const clusters = (res as any).clusters || []
    // 加载所有活跃集群和已结束的集群（已结束的可以手动清除）
    const active = clusters.filter((c: any) =>
      c.status === 'running' || c.status === 'interrupted' || c.status === 'completed' || c.status === 'failed'
    )
    for (const c of active) {
      const detail: any = await http.get(`/tests/cluster/${c.cluster_id}`)
      activeClusters.value.push({
        clusterId: c.cluster_id,
        testType: c.test_type,
        status: detail.status,
        nodes: detail.nodes || [],
        summary: detail.summary || { total: 0, completed: 0, failed: 0, running: 0 },
      })
    }
    // 只对运行中或中断的集群开启轮询
    if (activeClusters.value.some(c => c.status === 'running' || c.status === 'interrupted')) {
      refreshTimer = setInterval(refreshAllClusters, 5000)
    }
  } catch (e) {}
}

async function scanIPs() {
  scanning.value = true
  discoveredDevices.value = []
  try {
    const startParts = scanForm.startIp.split('.').map(Number)
    const endParts = scanForm.endIp.split('.').map(Number)
    const startNum = (startParts[0] << 24) | (startParts[1] << 16) | (startParts[2] << 8) | startParts[3]
    const endNum = (endParts[0] << 24) | (endParts[1] << 16) | (endParts[2] << 8) | endParts[3]

    if (endNum < startNum || endNum - startNum > 65535) {
      ElMessage.warning('IP 范围无效或过大（最多扫描 65535 个 IP）')
      scanning.value = false
      return
    }

    // 分批扫描，每批 50 个 IP
    const batchSize = 50
    const total = endNum - startNum + 1
    const batches = Math.ceil(total / batchSize)
    ElMessage.info(`开始扫描 ${total} 个 IP...`)

    for (let b = 0; b < batches; b++) {
      const batchStart = startNum + b * batchSize
      const batchEnd = Math.min(batchStart + batchSize - 1, endNum)
      const ips = []
      for (let i = batchStart; i <= batchEnd; i++) {
        ips.push(`${(i >> 24) & 0xff}.${(i >> 16) & 0xff}.${(i >> 8) & 0xff}.${i & 0xff}`)
      }

      try {
        const res: any = await http.post('/devices/network/scan', { ips }, { timeout: 120000 })
        const found = res.devices || []
        discoveredDevices.value.push(...found)
        ElMessage.success(`已扫描 ${Math.min(batchEnd - startNum + 1, total)}/${total}，发现 ${discoveredDevices.value.length} 台设备`)
      } catch (e: any) {
        // 如果批量扫描 API 不存在，使用单个 ping 的方式
        for (const ip of ips) {
          try {
            const checkRes: any = await http.get(`/devices/network/${ip}/info`)
            if (checkRes.device) {
              discoveredDevices.value.push({ ip, hostname: checkRes.device.hostname || '', status: 'online' })
            }
          } catch (e) {}
        }
      }
    }
  } catch (e: any) {
    ElMessage.error('扫描失败: ' + (e?.detail || '未知错误'))
  }
  scanning.value = false
}

function handleSelect(rows: any[]) {
  selectedDevices.value = rows
}

function selectAll() {
  deviceTableRef.value?.toggleAllSelection()
}

async function startCluster() {
  if (!selectedDevices.value.length) {
    ElMessage.warning('请先选择设备')
    return
  }
  starting.value = true
  try {
    const agingTestType = plConfig.value.agingTestType
    // SM13 与 SE13 同芯片但分别统计，产品型号按当前产品线取
    const productModel = currentLine.value === 'SM13' ? 'SM13' : (isCv84x6Line.value ? 'SE13' : 'SE9')
    const agingSeconds = clusterParams.agingUnit === 'hour'
      ? clusterParams.agingValue * 3600
      : clusterParams.agingValue * 60

    const devices = selectedDevices.value.map((d: any) => ({
      ip: d.ip,
      params: isCv84x6Line.value
        ? { aging_time: agingSeconds, chip_model: d.chip_model || 'cv84x6' }
        : { loop: clusterParams.loop, reboot: clusterParams.reboot, chip_model: d.chip_model || 'bm1688' },
    }))
    const res: any = await http.post('/tests/cluster', {
      test_type: agingTestType,
      product_model: productModel,
      devices,
      write_oem: clusterParams.writeOem,
    })

    // 启动集群
    await http.post(`/tests/cluster/${res.cluster_id}/start`)

    // 加入活跃列表
    const detail: any = await http.get(`/tests/cluster/${res.cluster_id}`)
    activeClusters.value.push({
      clusterId: res.cluster_id,
      testType: agingTestType,
      status: 'running',
      nodes: detail.nodes || [],
      summary: detail.summary || { total: 0, completed: 0, failed: 0, running: 0 },
    })
    void hydrateUploadFallback(detail.nodes || [])

    ElMessage.success(`老化测试已启动: ${res.cluster_id}`)

    // 启动定时刷新（如果还没启动）
    if (!refreshTimer) {
      refreshTimer = setInterval(refreshAllClusters, 5000)
    }
  } catch (e: any) {
    ElMessage.error('启动失败: ' + (e?.detail || '未知错误'))
  }
  starting.value = false
}

async function refreshAllClusters() {
  // 刷新所有活跃集群，移除已完成的
  const stillActive: ActiveCluster[] = []
  for (const cluster of activeClusters.value) {
    try {
      const res: any = await http.get(`/tests/cluster/${cluster.clusterId}`)
      const status = res.status
      if (status === 'completed' || status === 'failed' || status === 'stopped') {
        continue // 已结束，不再显示
      }
      stillActive.push({
        ...cluster,
        status,
        nodes: res.nodes || [],
        summary: res.summary || cluster.summary,
      })
    } catch (e) {
      // API 调用失败时保留现有集群状态，避免因网络抖动导致监控卡片消失
      stillActive.push(cluster)
    }
  }
  activeClusters.value = stillActive
  for (const cluster of stillActive) {
    void hydrateUploadFallback(cluster.nodes)
  }
  // 当所有集群结束时停止轮询
  if (stillActive.length === 0 && refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
}

// 上传进度：优先用后端结构化字段 progress.upload；老版本后端没有时
// 回退解析实时日志中的「上传进度: xx%」行，保证兼容。
function uploadInfo(node: any): any | null {
  const up = node?.progress?.upload
  if (up && up.phase && up.phase !== 'done') {
    return {
      percent: Math.min(100, Math.max(0, Number(up.percent) || 0)),
      sent: Number(up.sent) || 0,
      total: Number(up.total) || 0,
      attempt: Number(up.attempt) || 1,
      phase: up.phase,
    }
  }
  const fb = node?._uploadFallback
  if (fb && fb.phase !== 'done') return fb
  return null
}

function uploadText(node: any): string {
  const info = uploadInfo(node)
  if (!info) return ''
  let label = '上传进度'
  if (info.phase === 'verify') label = '校验 MD5'
  else if (info.phase === 'extract') label = '解压老化包'
  const mb = (v: number) => (v / 1024 / 1024).toFixed(0)
  let text = info.total > 0
    ? `${label} ${info.percent}%（${mb(info.sent)}/${mb(info.total)} MB）`
    : `${label} ${info.percent}%`
  if (info.attempt > 1) text += ` · 第 ${info.attempt} 次重传`
  return text
}

async function hydrateUploadFallback(nodes: any[]) {
  for (const node of nodes || []) {
    if (!node || node.status !== 'running') continue
    if (node?.progress?.upload) continue
    if (node.current_step_name !== 'upload_aging_files') continue
    try {
      const res: any = await http.get(`/tests/${node.test_id}/logs`, {
        params: { limit: 200 },
      })
      const lines = (res.logs || []).map((l: any) => l.message || '')
      let percent = -1
      let attempt = 1
      let sentBytes = 0
      let totalBytes = 0
      let phase = 'transfer'
      for (const line of lines) {
        const m = line.match(/上传进度:\s*(\d+)%\s*\((\d+)\s*\/\s*(\d+)\s*MB\)/)
        if (m) {
          percent = Number(m[1])
          sentBytes = Number(m[2]) * 1024 * 1024
          totalBytes = Number(m[3]) * 1024 * 1024
        }
        const a = line.match(/上传老化包 \(第 (\d+)\//)
        if (a) attempt = Number(a[1])
        if (line.includes('校验通过，开始解压')) phase = 'extract'
      }
      if (percent >= 0) {
        node._uploadFallback = {
          percent, sent: sentBytes, total: totalBytes, attempt, phase,
        }
      }
    } catch (e) {}
  }
}

async function dismissCluster(clusterId: string) {
  try {
    await http.delete(`/tests/cluster/${clusterId}`)
    activeClusters.value = activeClusters.value.filter(c => c.clusterId !== clusterId)
    ElMessage.success('已清除')
    if (activeClusters.value.length === 0 && refreshTimer) {
      clearInterval(refreshTimer)
      refreshTimer = null
    }
  } catch (e: any) {
    ElMessage.error('清除失败: ' + (e?.detail || '未知错误'))
  }
}

async function refreshSingleCluster(cluster: ActiveCluster) {
  try {
    const res: any = await http.get(`/tests/cluster/${cluster.clusterId}`)
    cluster.status = res.status
    cluster.nodes = res.nodes || []
    cluster.summary = res.summary || cluster.summary
    void hydrateUploadFallback(cluster.nodes)
  } catch (e) {}
}

async function resumeCluster(clusterId: string) {
  const cluster = activeClusters.value.find(c => c.clusterId === clusterId)
  if (!cluster) return
  cluster._resuming = true
  try {
    await http.post(`/tests/cluster/${clusterId}/resume`)
    ElMessage.success('监控已恢复')
    // 刷新该集群状态
    await refreshSingleCluster(cluster)
    if (!refreshTimer) {
      refreshTimer = setInterval(refreshAllClusters, 5000)
    }
  } catch (e: any) {
    ElMessage.error('恢复失败: ' + (e?.detail || '未知错误'))
  }
  cluster._resuming = false
}

function mapLogLines(rawLines: any[], source: string): any[] {
  return rawLines.map((l: any) => {
    if (typeof l === 'string') {
      return { timestamp: new Date().toISOString(), level: 'INFO', source, message: l }
    }
    return {
      timestamp: l.timestamp || new Date().toISOString(),
      level: l.level || 'INFO',
      source: l.source || source,
      message: l.message || String(l),
    }
  })
}

async function fetchNodeLogs(testId: string) {
  try {
    const res: any = await http.get(`/results/${testId}/logs`)
    const rawLines = res.lines || res.logs || []
    nodeLogs.value = mapLogLines(rawLines, 'aging')
  } catch (e) {}
}

async function fetchNodeSyslog(testId: string) {
  try {
    const res: any = await http.get(`/results/${testId}/syslog`)
    const rawLines = res.lines || []
    nodeSyslogs.value = mapLogLines(rawLines, 'syslog')
  } catch (e) {}
}

async function fetchNodeTemperature(testId: string) {
  try {
    const res: any = await http.get(`/tests/${testId}/temperature`)
    // log_parser 返回 {data: [{time, temp_c, aging_sec}], ...}，TempChart 需要 {time, temp}
    temperatureData.value = (res.data || []).map((d: any) => ({ time: d.time, temp: d.temp_c || d.temp }))
  } catch (e) {}
}

async function fetchNodeLoopTiming(testId: string) {
  try {
    const res: any = await http.get(`/tests/${testId}/loop-timing`)
    // log_parser 返回 {aging_loops: [{loop, duration_sec, status}], ...}
    loopTimingData.value = (res.aging_loops || res.data || []).map((l: any) => ({
      loop: l.loop,
      duration: l.duration_sec || l.duration || 0,
      status: l.status || (l.duration > 0 ? 'pass' : 'running'),
    }))
    loopTimingSummary.value = {
      total_loops: res.total_loops || 0,
      reboot_cycles: res.reboot_cycles || 0,
      is_running: res.is_running || false,
    }
  } catch (e) {}
}

async function fetchModuleLog() {
  if (!selectedNode.value || !selectedModule.value) return
  const testId = selectedNode.value.test_id
  try {
    const res: any = await http.get(`/tests/${testId}/module-log/${selectedModule.value}`)
    const rawLines = res.lines || []
    moduleLogs.value = mapLogLines(rawLines, `aging-${selectedModule.value}`)
    moduleLogCount.value = res.count || 0
  } catch (e) {}
}

function onModuleChange() {
  fetchModuleLog()
}

async function viewNodeDetail(node: any) {
  selectedNode.value = node
  detailVisible.value = true
  activeTab.value = 'log'
  await fetchNodeLogs(node.test_id)
}

function refreshNodeDetail() {
  if (!selectedNode.value || !detailVisible.value) return
  const testId = selectedNode.value.test_id
  // 只刷新当前激活的 tab 数据
  if (activeTab.value === 'log') {
    fetchNodeLogs(testId)
  } else if (activeTab.value === 'syslog') {
    fetchNodeSyslog(testId)
  } else if (activeTab.value === 'temp') {
    fetchNodeTemperature(testId)
  } else if (activeTab.value === 'timing') {
    fetchNodeLoopTiming(testId)
  } else if (activeTab.value === 'moduleLog') {
    fetchModuleLog()
  } else if (activeTab.value === 'ai') {
    // AI 分析 tab，组件自身处理
  }
}

function nodeTagType(status: string) {
  const map: Record<string, string> = { running: 'warning', completed: 'success', failed: 'danger', pending: 'info', interrupted: 'warning', unknown: 'info' }
  return map[status] || 'info'
}

function nodeStatusText(status: string) {
  const map: Record<string, string> = { running: '运行中', completed: '完成', failed: '失败', pending: '等待', stopped: '已停止', interrupted: '已中断', unknown: '未知' }
  return map[status] || status
}

function statusTagType(status: string) {
  const map: Record<string, string> = { running: 'warning', completed: 'success', failed: 'danger', pending: 'info', interrupted: 'warning', unknown: 'info' }
  return map[status] || 'info'
}

function statusText(status: string) {
  const map: Record<string, string> = { running: '运行中', completed: '完成', failed: '失败', pending: '等待', stopped: '已停止', interrupted: '已中断', unknown: '未知' }
  return map[status] || status
}
// ---------- 节点 SSH 控制台 ----------
const SSH_QUICK = [
  { label: '版本', command: 'bm_version' },
  { label: 'OEM', command: 'cat /factory/OEMconfig.ini' },
  { label: '老化日志', command: 'tail -n 200 /data/aging.log' },
  { label: '磁盘', command: 'df -h /data' },
  { label: '内存', command: 'free -m' },
  { label: 'TOP', command: 'top -bn1 | head -20' },
  { label: '老化进程', command: 'ps -ef | grep -i aging' },
  { label: '温度', command: 'sensors' },
]
const ssh = reactive({
  visible: false,
  ip: '',
  model: '',
  deviceSn: '',
  statusText: '',
  command: '',
  timeout: 30,
  running: false,
  outputs: [] as any[],
})

function openSsh(node: any) {
  ssh.ip = node?.device_ip || ''
  ssh.visible = true
  ssh.command = ''
  ssh.timeout = 30
  ssh.outputs = []
  ssh.model = node?.product_model || node?.params?.product || node?.params?.chip_model || ''
  ssh.deviceSn = node?.params?.device_sn || ''
  ssh.statusText = ''
  // 尝试从节点详情日志里拿设备型号/DEVICE_SN（失败不影响）
  if (node?.test_id) {
    http.get(`/tests/${node.test_id}`, { silent: true } as any).then((info: any) => {
      if (info?.serial_number) ssh.deviceSn = info.serial_number
      if (info?.product_model) ssh.model = info.product_model
    }).catch(() => {})
  }
}

async function runSsh(command?: string) {
  const cmd = String(command ?? ssh.command ?? '').trim()
  if (!cmd) { ElMessage.warning('请输入命令'); return }
  if (ssh.running) return
  ssh.running = true
  ssh.statusText = '执行中…'
  try {
    const res: any = await http.post(`/devices/${ssh.ip}/exec`,
      { command: cmd, timeout: ssh.timeout }, { timeout: (ssh.timeout + 15) * 1000 } as any)
    ssh.command = cmd
    ssh.outputs.unshift({
      command: cmd,
      stdout: res?.stdout || '',
      stderr: res?.stderr || '',
      exitCode: res?.exit_code ?? -1,
      durationMs: res?.duration_ms ?? 0,
      error: '',
    })
    ssh.statusText = `完成，退出码 ${res?.exit_code ?? -1}`
  } catch (e: any) {
    const msg = e?.response?.data?.detail || e?.message || '执行失败'
    ssh.outputs.unshift({
      command: cmd, stdout: '', stderr: '', exitCode: -1,
      durationMs: 0, error: msg,
    })
    ssh.statusText = msg
    ElMessage.error(msg)
  } finally {
    ssh.running = false
    if (ssh.outputs.length > 20) ssh.outputs.length = 20
  }
}

// ---------- 重新老化 ----------
async function reageCluster(cluster: ActiveCluster) {
  (cluster as any)._reaging = true
  try {
    const res: any = await http.post(`/tests/cluster/${cluster.clusterId}/reage`, {})
    const newId = res?.cluster_id
    if (!newId) throw new Error('响应缺少 cluster_id')
    await http.post(`/tests/cluster/${newId}/start`)
    const detail: any = await http.get(`/tests/cluster/${newId}`)
    activeClusters.value.push({
      clusterId: newId,
      testType: res.test_type,
      status: 'running',
      nodes: detail.nodes || [],
      summary: detail.summary || { total: 0, completed: 0, failed: 0, running: 0 },
    })
    void hydrateUploadFallback(detail.nodes || [])
    ElMessage.success(`已重新开始老化: ${newId}`)
    if (!refreshTimer) refreshTimer = setInterval(refreshAllClusters, 5000)
  } catch (e: any) {
    ElMessage.error('重新老化失败: ' + (e?.response?.data?.detail || e?.message || '未知错误'))
  } finally {
    (cluster as any)._reaging = false
  }
}

async function reageNode(cluster: ActiveCluster, node: any) {
  if (!node?.device_ip) return
  try {
    const res: any = await http.post(`/tests/cluster/${cluster.clusterId}/reage`,
      { device_ips: [node.device_ip] })
    const newId = res?.cluster_id
    if (!newId) throw new Error('响应缺少 cluster_id')
    await http.post(`/tests/cluster/${newId}/start`)
    const detail: any = await http.get(`/tests/cluster/${newId}`)
    activeClusters.value.push({
      clusterId: newId,
      testType: res.test_type,
      status: 'running',
      nodes: detail.nodes || [],
      summary: detail.summary || { total: 0, completed: 0, failed: 0, running: 0 },
    })
    void hydrateUploadFallback(detail.nodes || [])
    ElMessage.success(`已重新开始老化: ${node.device_ip}`)
    if (!refreshTimer) refreshTimer = setInterval(refreshAllClusters, 5000)
  } catch (e: any) {
    ElMessage.error('重新老化失败: ' + (e?.response?.data?.detail || e?.message || '未知错误'))
  }
}

// ---------- 节点交互式 SSH Shell ----------
const shellHost = ref<HTMLElement | null>(null)
const shell = reactive({
  visible: false,
  ip: '',
  deviceSn: '',
  status: '',
})
let shellTerm: Terminal | null = null
let shellFit: FitAddon | null = null
let shellWs: WebSocket | null = null

function openShell(node: any) {
  shell.ip = node?.device_ip || ''
  shell.deviceSn = node?.params?.device_sn || ''
  shell.status = ''
  shell.visible = true
  nextTick(() => setTimeout(initShell, 60))
}

function initShell() {
  closeShell()
  if (!shellHost.value || !shell.ip) return
  const term = new Terminal({
    cursorBlink: true,
    fontSize: 14,
    fontFamily: 'Menlo, Consolas, "DejaVu Sans Mono", monospace',
    scrollback: 5000,
    theme: { background: '#000000', foreground: '#d0d0d0' },
  })
  const fit = new FitAddon()
  term.loadAddon(fit)
  term.open(shellHost.value)
  fit.fit()
  shellTerm = term
  shellFit = fit

  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const url = `${proto}://${location.host}/ws/v1/devices/${encodeURIComponent(shell.ip)}/shell?cols=${term.cols}&rows=${term.rows}`
  const ws = new WebSocket(url)
  shellWs = ws
  shell.status = '连接中…'

  ws.onopen = () => {
    shell.status = '已连接'
    fitShell()
  }
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data)
      if (msg.type === 'output') term.write(String(msg.data || ''))
      else if (msg.type === 'error') {
        term.write(`\r\n\x1b[31m[error] ${msg.message}\x1b[0m\r\n`)
        shell.status = '错误'
      } else if (msg.type === 'exit') {
        term.write('\r\n\x1b[33m[session closed]\x1b[0m\r\n')
        shell.status = '已断开'
      }
    } catch {
      term.write(String(ev.data))
    }
  }
  ws.onclose = () => { shell.status = '已断开' }
  ws.onerror = () => { shell.status = '连接失败' }
  term.onData((data) => {
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'input', data }))
    }
  })
  term.onResize(() => sendShellResize())
  term.focus()
  window.addEventListener('resize', fitShell)
}

function sendShellResize() {
  if (!shellWs || shellWs.readyState !== WebSocket.OPEN || !shellTerm) return
  shellWs.send(JSON.stringify({ type: 'resize', cols: shellTerm.cols, rows: shellTerm.rows }))
}

function fitShell() {
  if (!shellFit || !shellTerm) return
  try { shellFit.fit(); sendShellResize() } catch { /* ignore */ }
}

function clearShell() {
  shellTerm?.clear()
}

function closeShell() {
  window.removeEventListener('resize', fitShell)
  if (shellWs) {
    try { shellWs.close() } catch { /* ignore */ }
    shellWs = null
  }
  if (shellTerm) {
    try { shellTerm.dispose() } catch { /* ignore */ }
    shellTerm = null
  }
  shellFit = null
}

// ---------- 老化 AI 分析 ----------
const agingAi = reactive({
  visible: false,
  ip: '',
  testId: '',
  loading: false,
  level: '',
  report: '',
  aiReport: '',
  aiUsed: false,
  aiError: '',
  error: '',
})
const agingAiTagType = computed(() => {
  const l = agingAi.level
  return l === 'PASS' ? 'success'
    : l === 'PASS_WITH_RISK' ? 'warning'
    : l === 'FAIL' ? 'danger' : 'info'
})

function renderMarkdown(text: string): string {
  if (!text) return ''
  try {
    marked.setOptions({ gfm: true, breaks: true })
    const html = marked.parse(text, { async: false }) as string
    return DOMPurify.sanitize(html)
  } catch {
    const escaped = text.replace(/&/g, '&amp;')
      .replace(/</g, '&lt;').replace(/>/g, '&gt;')
    return `<pre>${escaped}</pre>`
  }
}
const agingAiReportHtml = computed(() => renderMarkdown(agingAi.report))
const agingAiNarrativeHtml = computed(() => renderMarkdown(agingAi.aiReport))

async function openAgingAi(node: any) {
  const testId = node?.test_id
  if (!testId) { ElMessage.warning('节点没有 test_id'); return }
  agingAi.visible = true
  agingAi.ip = node?.device_ip || ''
  agingAi.testId = testId
  agingAi.loading = true
  agingAi.level = ''
  agingAi.report = ''
  agingAi.aiReport = ''
  agingAi.aiUsed = false
  agingAi.aiError = ''
  agingAi.error = ''
  try {
    const r: any = await http.post(`/ai/analyze/aging/${testId}`, {},
      { timeout: 180000, silent: true } as any)
    agingAi.level = r?.level || ''
    agingAi.report = r?.report || ''
    agingAi.aiReport = r?.ai_report || ''
    agingAi.aiUsed = !!r?.ai_used
    agingAi.aiError = r?.ai_error || ''
    if (!r?.report && !r?.ai_report) agingAi.error = '分析没有返回内容'
  } catch (e: any) {
    agingAi.error = e?.response?.data?.detail || e?.message || 'AI 分析失败'
  } finally {
    agingAi.loading = false
  }
}
</script>

<style scoped>
.cluster-view {
  max-width: 1400px;
  margin: 0 auto;
}
.page-title {
  font-size: 24px;
  margin-bottom: 16px;
}
.section-card {
  margin-bottom: 16px;
  background-color: var(--bg-card);
  border-color: var(--border-color);
}
.cluster-card-header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}
.cluster-card-title {
  font-weight: 600;
  font-size: 14px;
}
.scan-hint {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 8px;
}
.cluster-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}
.node-card {
  cursor: pointer;
  border: 2px solid var(--border-color);
  transition: border-color 0.3s;
}
.node-card:hover {
  border-color: var(--accent);
}
.node-card.running {
  border-color: #e6a23c;
}
.node-card.completed {
  border-color: #67c23a;
}
.node-card.failed {
  border-color: #f56c6c;
}
.node-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}
.node-ip {
  font-weight: bold;
  font-family: var(--font-mono);
  font-size: 14px;
}
.node-sns {
  margin: 4px 0 6px;
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.5;
  word-break: break-all;
}
.node-body {
  font-size: 12px;
}
.node-temp {
  color: #f56c6c;
  margin-bottom: 4px;
}
.node-error {
  margin-bottom: 4px;
  cursor: help;
}
.node-step {
  margin-top: 4px;
}
.step-text {
  font-size: 11px;
  color: var(--text-secondary);
}
.node-upload {
  margin-top: 6px;
}
.upload-text {
  display: block;
  font-size: 11px;
  color: var(--text-secondary);
  margin-top: 2px;
}
.node-actions {
  display: flex;
  gap: 4px;
  margin-top: 4px;
}
.ssh-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 13px;
  margin-bottom: 8px;
}
.ssh-quick {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}
.ssh-input {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
}
.ssh-output {
  max-height: 55vh;
  overflow-y: auto;
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 4px;
  padding: 8px;
}
.ssh-block {
  margin-bottom: 10px;
}
.ssh-cmdline {
  font-family: monospace;
  font-size: 12px;
  color: var(--accent);
}
.ssh-stdout, .ssh-stderr {
  margin: 4px 0 0;
  padding: 6px;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  background: var(--bg-page);
  border-radius: 3px;
}
.ssh-stderr { color: #e6a23c; }
.ssh-error { color: #f56c6c; font-size: 12px; margin-top: 4px; }
.shell-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
  font-size: 13px;
}
.shell-host {
  height: 62vh;
  background: #000;
  border-radius: 4px;
  padding: 6px;
  overflow: hidden;
}
.ai-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  font-size: 13px;
}
.ai-subtitle {
  margin: 12px 0 6px;
}
.ai-report {
  max-height: 55vh;
  overflow: auto;
  word-break: break-word;
  font-size: 13px;
  line-height: 1.6;
  background: var(--bg-page);
  border: 1px solid var(--border-color);
  border-radius: 4px;
  padding: 12px 14px;
  margin: 0;
}
.markdown-body h2 { font-size: 18px; margin: 8px 0 8px; }
.markdown-body h3 { font-size: 15px; margin: 12px 0 6px; }
.markdown-body h4 { font-size: 14px; margin: 10px 0 4px; }
.markdown-body p { margin: 6px 0; }
.markdown-body ul, .markdown-body ol { padding-left: 22px; margin: 4px 0; }
.markdown-body li { margin: 2px 0; }
.markdown-body code {
  background: rgba(0, 0, 0, 0.06);
  padding: 1px 4px;
  border-radius: 3px;
  font-family: var(--font-mono);
  font-size: 12px;
}
.markdown-body pre {
  background: #1b1b1b;
  color: #e0e0e0;
  padding: 8px 10px;
  border-radius: 4px;
  overflow: auto;
}
.markdown-body pre code { background: none; color: inherit; padding: 0; }
.markdown-body table { border-collapse: collapse; margin: 6px 0; }
.markdown-body th, .markdown-body td {
  border: 1px solid var(--border-color);
  padding: 4px 8px;
}
.markdown-body blockquote {
  border-left: 3px solid var(--border-color);
  margin: 6px 0;
  padding-left: 10px;
  color: var(--text-secondary);
}
.summary-text {
  margin-left: 12px;
  font-size: 13px;
  color: var(--text-secondary);
}
.module-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.module-hint {
  font-size: 12px;
  color: var(--text-secondary);
}
.chip-info {
  display: inline-block;
  background: #e6f7ff;
  color: #1890ff;
  padding: 0 6px;
  border-radius: 3px;
  font-size: 12px;
  margin-left: 6px;
}
.module-info {
  display: inline-block;
  background: #fff7e6;
  color: #fa8c16;
  padding: 0 6px;
  border-radius: 3px;
  font-size: 12px;
  margin-left: 4px;
}
.ddr-info {
  display: inline-block;
  background: #f6ffed;
  color: #52c41a;
  padding: 0 6px;
  border-radius: 3px;
  font-size: 12px;
  margin-left: 4px;
}
.sdk-info {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--accent);
}
.text-muted { color: #999; }
</style>