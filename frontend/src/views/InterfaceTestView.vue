<template>
  <div class="cluster-view">
    <div class="page-head">
      <h2 class="page-title">接口测试</h2>
      <template v-if="isCv84x6Line">
        <el-button type="primary" plain @click="dtsConfigVisible = true">DTS 配置</el-button>
        <span class="current-dts">当前DTS：{{ fixedDtsType || effectiveDts || '未固定' }}</span>
      </template>
    </div>

    <!-- 按工位接口循环任务 -->
    <el-card shadow="never" class="section-card" v-if="loopTasks.length">
      <template #header>
        <div class="auto-header">
          <span>接口循环任务（{{ loopTasks.length }}）</span>
          <el-button size="small" @click="loadLoopTasks">刷新</el-button>
        </div>
      </template>
      <el-table :data="loopTasks" size="small" empty-text="暂无循环任务"
                @row-dblclick="openLoopDetail">
        <el-table-column label="工位" width="110">
          <template #default="{ row }">{{ row.name || row.station_no }}</template>
        </el-table-column>
        <el-table-column prop="station_ip" label="IP" width="130" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="loopTagType(row.status)">{{ loopStatusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="Device SN" min-width="170">
          <template #default="{ row }">
            <span>{{ row.current_device_sn || '-' }}</span>
            <div v-if="row.last_passed_sn" class="hint">上次通过：{{ row.last_passed_sn }}</div>
          </template>
        </el-table-column>
        <el-table-column label="轮次" width="90">
          <template #default="{ row }">{{ row.current_cycle || 0 }}</template>
        </el-table-column>
        <el-table-column label="当前步骤" min-width="170">
          <template #default="{ row }">
            <span>{{ loopStepText(row.current_step) || '-' }}</span>
            <div v-if="row.current_step === 'waiting_flash'" class="hint flash-hint">
              请重启板子开始刷机（U-Boot 自动 TFTP）
            </div>
          </template>
        </el-table-column>
        <el-table-column label="通过/失败" width="100">
          <template #default="{ row }">{{ row.total_pass || 0 }} / {{ row.total_fail || 0 }}</template>
        </el-table-column>
        <el-table-column label="最近结果" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.last_result" size="small"
                    :type="row.last_result === 'pass' ? 'success' : 'danger'">
              {{ row.last_result === 'pass' ? 'PASS' : 'FAIL' }}
            </el-tag>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column prop="message" label="说明" min-width="220" show-overflow-tooltip />
        <el-table-column label="操作" width="440" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary"
                       @click="openLoopDetail(row)">详情</el-button>
            <el-button v-if="row.current_test_id" link type="primary"
                       @click="openLoopTest(row)">查看测试</el-button>
            <el-button v-if="row.status === 'running' || row.status === 'pausing'"
                       link type="warning" @click="loopAction(row, 'pause')">暂停</el-button>
            <el-button v-if="row.status === 'paused' || row.status === 'stopped'"
                       link type="primary" @click="loopAction(row, 'resume')">恢复</el-button>
            <el-button v-if="row.status !== 'stopped'"
                       link type="danger" @click="loopAction(row, 'stop')">停止</el-button>
            <el-button v-if="row.status === 'stopped' && row.last_result === 'fail'
                              && row.current_step !== 'oem_failed'"
                       link type="danger" @click="loopDefective(row)">不良品</el-button>
            <el-button v-if="(row.status === 'stopped' || row.status === 'paused')
                              && row.current_device_sn"
                       link type="warning" @click="loopForceRelease(row)">释放SN</el-button>
            <el-button v-if="row.status === 'stopped' || row.status === 'paused'"
                       link type="danger" @click="loopDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="tftpStations.length" class="tftp-panel">
        <div class="tftp-head">
          <span>TFTP 升级进展（按工位）</span>
          <el-tag size="small" type="warning">{{ tftpStations.length }} 个工位刷机中</el-tag>
        </div>
        <div v-for="st in tftpStations" :key="st.peer_ip" class="tftp-row">
          <span class="tftp-station">{{ st.station_name || st.peer_ip }}</span>
          <el-progress :percentage="Math.min(100, Number(st.percent || 0))"
                       :stroke-width="10" style="flex: 1; min-width: 140px" />
          <span class="tftp-meta">
            {{ st.files_done }}/{{ st.files_total }} 个文件 · {{ st.sent_mb }} MB · {{ st.speed_mibps }} MiB/s
          </span>
        </div>
      </div>
    </el-card>

    <!-- 循环任务详情：任务、当前测试 case 进度、历史轮次 -->
    <el-dialog v-model="loopDetailVisible" title="接口循环任务详情" width="1000px"
               destroy-on-close @closed="stopLoopDetail">
      <div v-if="loopDetail">
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="工位">
            {{ loopDetail.name || loopDetail.station_no }}（{{ loopDetail.station_ip }}）
          </el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag size="small" :type="loopTagType(loopDetail.status)">
              {{ loopStatusText(loopDetail.status) }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="轮次">{{ loopDetail.current_cycle || 0 }}</el-descriptions-item>
          <el-descriptions-item label="当前 Device SN">
            {{ loopDetail.current_device_sn || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="上次通过">
            {{ loopDetail.last_passed_sn || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="通过/失败">
            {{ loopDetail.total_pass || 0 }} / {{ loopDetail.total_fail || 0 }}
          </el-descriptions-item>
          <el-descriptions-item label="当前步骤" :span="2">
            {{ loopStepText(loopDetail.current_step) || '-' }}
            <el-tag v-if="loopDetail.current_step === 'waiting_flash'" size="small"
                    type="warning" style="margin-left: 6px">请重启板子开始刷机</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="产测码">{{ loopDetail.test_code || '-' }}</el-descriptions-item>
          <el-descriptions-item label="说明" :span="3">{{ loopDetail.message || '-' }}</el-descriptions-item>
        </el-descriptions>

        <div class="sn-head" style="margin-top: 14px">
          <span>当前接口测试 case 进度</span>
          <el-button v-if="loopDetail.current_test_id" size="small" text
                     @click="openLoopTest(loopDetail)">打开测试详情/日志</el-button>
        </div>
        <template v-if="loopTest">
          <div class="hint" style="margin-bottom: 6px">
            测试 {{ loopTest.test_id }} · {{ loopTest.status }} ·
            当前步骤 {{ loopTest.current_step_label || loopTest.current_step_name || loopTest.current_step || '-' }}
            <span v-if="loopTest.progress?.upload_test_files">
              · 上传 {{ loopTest.progress.upload_test_files.percent || 0 }}%
              （{{ uploadPhaseText(loopTest.progress.upload_test_files) }}）
            </span>
            <span v-else-if="loopTest.progress?.upload">
              · 上传 {{ loopTest.progress.upload.percent || 0 }}%
            </span>
          </div>
          <el-progress
            v-if="loopTest.progress?.upload_test_files || loopTest.progress?.upload"
            :percentage="uploadPercent(loopTest)"
            :stroke-width="8" style="margin-bottom: 6px" />
          <el-table :data="loopTestSteps" size="small" height="260"
                    empty-text="尚未产生步骤" :row-class-name="stepRowClass">
            <el-table-column label="#" width="50">
              <template #default="{ row }">{{ (row.step_index ?? 0) + 1 }}</template>
            </el-table-column>
            <el-table-column label="步骤" min-width="180">
              <template #default="{ row }">
                {{ row.step_label || row.step_name || row.name || '-' }}
              </template>
            </el-table-column>
            <el-table-column label="结果" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="stepTagType(row.result)">
                  {{ stepResultText(row.result) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="耗时" width="90">
              <template #default="{ row }">
                {{ row.duration_ms ? (row.duration_ms / 1000).toFixed(1) + 's' : '-' }}
              </template>
            </el-table-column>
            <el-table-column prop="message" label="消息" min-width="300"
                             show-overflow-tooltip />
          </el-table>
          <div class="sn-head" style="margin-top: 10px">
            <span>实时日志（增量）</span>
            <el-button size="small" text @click="clearLoopLogs">清空</el-button>
          </div>
          <LogViewer :logs="loopLogs" />
        </template>
        <el-empty v-else description="当前没有进行中的接口测试" :image-size="60" />

        <div class="sn-head" style="margin-top: 14px">
          <span>最近轮次（{{ loopRuns.length }}）</span>
        </div>
        <el-table :data="loopRuns" size="small" height="240" empty-text="还没有完成轮次">
          <el-table-column prop="cycle" label="轮次" width="70" />
          <el-table-column prop="device_sn" label="Device SN" min-width="170" />
          <el-table-column label="结果" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="row.passed ? 'success' : 'danger'">
                {{ row.passed ? 'PASS' : 'FAIL' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="失败项" min-width="300">
            <template #default="{ row }">
              <span class="hint">{{ parseFailItems(row.fail_items).join('；') || '-' }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="started_at" label="开始" width="160" />
          <el-table-column prop="finished_at" label="结束" width="160" />
        </el-table>
      </div>
    </el-dialog>

    <!-- IP 段扫描 -->
    <el-card shadow="never" class="section-card">
      <template #header>IP 段扫描</template>
      <el-form :inline="true">
        <el-form-item label="DHCP">
          <el-switch v-model="dhcpEnabled" />
        </el-form-item>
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
      <div class="scan-hint">
        扫描局域网内的设备（通过 ping 检测在线状态）。
        {{ dhcpEnabled ? 'DHCP 模式：动态网段 10.80.40.1 ~ 10.80.40.254' : '静态模式（默认）：只扫描 LAN 口 192.168.150.1；多台静态地址不同时请手动修改结束 IP' }}
      </div>
    </el-card>

    <!-- 静态产线自动测试（非 DHCP） -->
    <el-card shadow="never" class="section-card" v-if="!dhcpEnabled && isCv84x6Line">
      <template #header>
        <div class="auto-header">
          <span>静态产线连续测试</span>
          <el-tag :type="autoMode ? 'success' : 'info'" size="small">
            {{ autoMode ? '后台连续测试中' : '测试中止' }}
          </el-tag>
          <el-button v-if="autoMode" size="small" @click="stopCluster">停止自动测试</el-button>
          <el-button v-else size="small" type="primary" plain @click="startAutoIfReady">恢复连续测试</el-button>
        </div>
      </template>
      <el-form :inline="true">
        <el-form-item label="配置模板">
          <el-select v-model="selectedProfileName" placeholder="请选择配置模板" style="width: 280px" @change="onProfileSelect">
            <el-option v-for="p in profilesShown" :key="p.name" :label="p.name" :value="p.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="扫描范围">
          <el-input v-model="scanForm.startIp" style="width: 140px" /> ~
          <el-input v-model="scanForm.endIp" style="width: 140px" />
        </el-form-item>
        <el-form-item>
          <el-button size="small" @click="resetAutoTested" :disabled="!autoMode">重置已测记录</el-button>
        </el-form-item>
      </el-form>
      <div class="scan-hint">
        默认按照配置模板自动化测试：持续扫描 → 自动切换 DTS → 弹窗选号烧录 OEM → 自动执行接口测试 → 结果确认后继续。
        <br>当前状态：{{ autoState || '未启动' }}（本次已测 {{ autoTestedCount }} 台）
      </div>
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
          <template #default>
            <el-tag type="success" size="small">在线</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 测试参数 -->
    <el-card shadow="never" class="section-card" v-if="selectedDevices.length">
      <template #header>接口测试 (已选 {{ selectedDevices.length }} 台设备)</template>

      <!-- Profile 选择 -->
      <div class="profile-select-row" v-if="profilesShown.length">
        <span class="profile-select-label">配置模板：</span>
        <el-select
          v-model="selectedProfileName"
          placeholder="选择配置模板以应用默认测试选项"
          clearable
          @change="onProfileSelect"
          style="width: 280px"
        >
          <el-option
            v-for="p in profilesShown"
            :key="p.name"
            :label="p.name"
            :value="p.name"
          />
        </el-select>
      </div>

      <!-- 测试项目列表 -->
      <div class="case-header">
        <span class="case-title">测试项目（已选 {{ enabledCount }}/{{ testCases.length }}）</span>
        <el-button size="small" text @click="toggleAllCases(true)" v-if="enabledCount < testCases.length">全选</el-button>
        <el-button size="small" text @click="toggleAllCases(false)" v-if="enabledCount > 0">取消全选</el-button>
      </div>

      <div class="case-groups" v-if="testCases.length">
        <div v-for="group in caseGroups" :key="group.label" class="case-group">
          <div class="case-group-label">{{ group.label }}</div>
          <div class="case-group-items">
            <el-checkbox
              v-for="c in group.cases"
              :key="c.name"
              :model-value="c.enabled"
              :label="c.label"
              @change="(val: boolean) => onCaseToggle(c, val)"
            />
          </div>
        </div>
      </div>
      <span v-if="!testCases.length" class="loading-cases">加载测试项目中...</span>

      <el-form :inline="true" style="margin-top: 16px">
        <el-form-item label="写入OEM" v-if="!isCv84x6Line">
          <el-switch v-model="clusterParams.writeOem" />
        </el-form-item>
        <el-form-item>
          <el-button v-if="dhcpEnabled || !isCv84x6Line" type="primary" size="large" @click="startCluster" :loading="starting">
            开始接口测试
          </el-button>
          <span v-if="isCv84x6Line" class="current-dts">
            当前DTS：{{ deviceDts || effectiveDts || '未固定' }}
          </span>
          <el-button size="large" @click="stopCluster" v-if="activeClusters.some(c => c.status === 'running')" type="danger">
            停止测试
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 运行状态 -->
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
          <div class="node-body">
            <div class="node-error" v-if="node.error_message">
              <el-tooltip :content="node.error_message" placement="top">
                <el-tag type="danger" size="small" effect="dark">启动失败</el-tag>
              </el-tooltip>
            </div>
            <div class="node-step" v-if="node.current_step">
              <el-progress
                :percentage="Math.round((node.current_step / (node.total_steps || 1)) * 100)"
                :stroke-width="6"
                :color="node.status === 'failed' ? '#f56c6c' : '#409eff'"
              />
              <span class="step-text">步骤 {{ node.current_step }}/{{ node.total_steps }}</span>
            </div>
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
        <el-tab-pane label="系统日志" name="syslog">
          <LogViewer :logs="nodeSyslogs" />
        </el-tab-pane>
        <el-tab-pane label="测试步骤" name="steps">
          <el-table :data="nodeSteps" size="small" style="margin-top: 8px">
            <el-table-column prop="step_index" label="序号" width="60" />
            <el-table-column label="步骤" min-width="150">
              <template #default="{ row }">
                {{ row.step_label || row.step_name }}
              </template>
            </el-table-column>
            <el-table-column prop="result" label="结果" width="80">
              <template #default="{ row }">
                <el-tag :type="row.result === 'pass' ? 'success' : row.result === 'pending' ? 'info' : 'danger'" size="small">
                  {{ row.result === 'pass' ? '通过' : row.result === 'pending' ? '等待' : '失败' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="耗时" width="100">
              <template #default="{ row }">
                {{ row.duration_ms ? (row.duration_ms / 1000).toFixed(1) + 's' : '-' }}
              </template>
            </el-table-column>
            <el-table-column prop="message" label="消息" min-width="200" show-overflow-tooltip />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-dialog>

    <InteractDialog :request="currentInteraction" @response="onInteractionResponse" />
    <OemBurnDialog
      v-model="oemVisible"
      :device-ip="oemDeviceIp"
      :default-product-type="oemDefaultProductType"
      :default-module-type="selectedProfileModuleType"
      :default-dts-type="effectiveDts"
      @done="onOemDone"
    />

    <!-- DTS 配置（开始测试前固定） -->
    <el-dialog v-model="dtsConfigVisible" title="DTS 配置（开始测试前固定）" width="560px"
               :close-on-click-modal="false" :close-on-press-escape="false">
      <el-alert type="info" :closable="false" show-icon
                title="先固定 DTS，后续自动/手动扫描都使用这个 DTS。"
                style="margin-bottom: 12px" />
      <el-form label-width="120px">
        <el-form-item label="DTS_TYPE">
          <el-select v-model="fixedDtsType" filterable allow-create clearable style="width: 100%"
                     placeholder="选择或输入 DTS">
            <el-option-group v-for="(list, g) in dtsGroupsShown" :key="g" :label="g">
              <el-option v-for="d in list" :key="d" :label="d" :value="d" />
            </el-option-group>
          </el-select>
        </el-form-item>
        <el-form-item label="当前设备">
          <el-tag v-if="selectedDevices.length === 1" type="info">{{ selectedDevices[0].ip }}</el-tag>
          <span v-else class="text-muted">未选择 / 多台（批量时逐台切换）</span>
        </el-form-item>
        <el-form-item label="设备当前 DTS">
          <span>{{ deviceDts || '未知（未选择设备或读取失败）' }}</span>
        </el-form-item>
        <el-form-item label="确定时动作">
          <el-checkbox v-model="dtsSwitchOnConfirm" :disabled="selectedDevices.length !== 1">
            同时把 DTS 切到已选设备
          </el-checkbox>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dtsConfigVisible = false">稍后配置</el-button>
        <el-button type="primary" :loading="dtsConfirming" @click="confirmDtsConfig">确定</el-button>
      </template>
    </el-dialog>

    <!-- 自动测试结果 -->
    <el-dialog v-model="autoResultVisible" title="测试完成" width="560px"
               :close-on-click-modal="false" :close-on-press-escape="false" :show-close="false">
      <div v-if="autoResult">
        <el-result :icon="autoResult.success ? 'success' : 'error'"
                   :title="autoResult.success ? '测试通过' : '测试失败'"
                   :sub-title="autoResult.ip" />
        <div class="auto-result-info">
          <div>SN：{{ autoResult.sn0 }} / {{ autoResult.sn1 }}</div>
          <div>MAC：{{ autoResult.mac0 }} / {{ autoResult.mac1 }}</div>
          <div v-if="autoResult.failedSteps.length">失败原因：{{ autoResult.failedSteps.join('、') }}</div>
        </div>
        <div class="auto-result-hint">
          {{ autoResult.success ? '测试通过，请更换下一台设备。' : '测试失败，请检查设备或更换后重试。' }}
          换板完成后点击「已换板，继续扫描」。
        </div>
      </div>
      <template #footer>
        <el-button @click="exitAutoFromResult">退出连续测试</el-button>
        <el-button type="primary" @click="continueAutoFromResult">已换板，继续扫描</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
defineOptions({ name: 'InterfaceTestView' })
import { ref, reactive, computed, watch, onMounted, onUnmounted, onActivated, onDeactivated } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Refresh, Delete } from '@element-plus/icons-vue'
import LogViewer from '@/components/LogViewer.vue'
import InteractDialog from '@/components/InteractDialog.vue'
import OemBurnDialog from '@/components/OemBurnDialog.vue'
import http from '@/api/http'
import { configApi } from '@/api/config'
import { testApi } from '@/api/test'
import { useProductLine } from '@/stores/productLine'
import { useRouter } from 'vue-router'

const { current: currentLine, defaultTestType, config: plConfig } = useProductLine()

// 产品线 → 测试记录中的产品型号（SM13 与 SE13 同芯片但需分开统计）
const PRODUCT_MODEL_BY_LINE: Record<string, string> = {
  Athena2: 'SE9',
  X2: 'SE13',
  SM13: 'SM13',
}
function productModelOf(line: string): string {
  return PRODUCT_MODEL_BY_LINE[line] || 'SE9'
}


// DHCP 开关：默认关闭 -> 静态 LAN 口网段；开启 -> 动态网段
const dhcpEnabled = ref(localStorage.getItem('ifaceDhcp') === '1')
const scanForm = reactive({
  startIp: dhcpEnabled.value ? '10.80.40.1' : '192.168.150.1',
  endIp: dhcpEnabled.value ? '10.80.40.254' : '192.168.150.1',
})
const scanning = ref(false)
const starting = ref(false)
const refreshing = ref(false)
const resuming = ref(false)
const discoveredDevices = ref<any[]>([])
const selectedDevices = ref<any[]>([])
const deviceTableRef = ref()

const clusterParams = reactive({ writeOem: false })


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

// Profile 选择
const profiles = ref<any[]>([])
// 模板下拉按产品线过滤，避免在 SM13 线选中 SE13 模板把测试类型/型号改串
const profilesShown = computed(() => {
  const allowed = plConfig.value.profiles || []
  if (!allowed.length) return profiles.value
  return profiles.value.filter((p: any) => allowed.includes(p.name))
})
const selectedProfileName = ref('')

// 测试类型（隐藏，由 profile 选择驱动）
const currentTestType = ref(defaultTestType.value || "se9_interface_test")
// 从当前产品线推导产品型号（页面在 X2 / SM13 下打开时 watch 不会触发，必须初始化正确）
const currentProductModel = ref(productModelOf(currentLine.value))

// 测试项目
const testCases = ref<any[]>([])
const enabledCount = computed(() => testCases.value.filter((c: any) => c.enabled).length)

function currentTestOptions(): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  for (const c of testCases.value) out[c.name] = !!c.enabled
  return out
}

// 测试用例分组定义
const caseGroupDefs: { label: string; names: string[] }[] = [
  { label: '烧录', names: ['burn_emmc', 'burn_oem', 'burn_board_sn', 'burn_device_sn', 'set_interface_flag'] },
  { label: '基础检查', names: ['chip_type_check', 'ddr_size_check', 'firmware_version_check', 'emmc_check'] },
  { label: '外设自动检查', names: ['audio_check', 'audio_digital_loopback_check', 'usb_check', 'sdcard_check', 'hdmi_camera_check', 'i2c_pmbus_check', 'i2c_rtc_check', 'uart_loopback_check', 'can_loopback_check', 'fan_tach_check', 'pcie_loopback_check', 'usb1_uart0_loopback_check', 'usb0_rtc_uart_loopback_check', 'can_check', 'phoenix_check', 'rs232_check', 'rs485_check', 'io_check'] },
  { label: '网络检查', names: ['eth_check', '4g_check', '5g_check', 'wifi_check', 'bluetooth_check'] },
  { label: '存储/文件', names: ['drive_check', 'upload_test_files', 'remove_test_files'] },
  { label: '外设人工检查', names: ['led_check', 'hdmi_check', 'power_key_check', 'reset_key_check', 'rtc_cell_check'] },
]

const caseGroups = computed(() => {
  const caseMap = new Map(testCases.value.map((c: any) => [c.name, c]))
  return caseGroupDefs.map(group => ({
    label: group.label,
    cases: group.names.map(name => caseMap.get(name)).filter(Boolean),
  })).filter(g => g.cases.length > 0)
})

const detailVisible = ref(false)
const selectedNode = ref<any>(null)
const activeTab = ref('syslog')
const nodeSyslogs = ref<any[]>([])
const nodeSteps = ref<any[]>([])

let refreshTimer: any = null
let detailRefreshTimer: any = null
let interactionTimer: any = null
let loopTimer: any = null
const loopTasks = ref<any[]>([])
const router = useRouter()

// 循环任务详情：任务字段 + 当前测试 case 进度 + 最近轮次
const loopDetailVisible = ref(false)
const loopDetail = ref<any>(null)
const loopRuns = ref<any[]>([])
const loopTest = ref<any>(null)
let loopDetailTimer: any = null
// 按工位 TFTP 升级进展（SM13 接口循环：写 OEM 后清 ATFT，板子重启自动刷机）
const tftpStations = ref<any[]>([])
// 循环任务详情里的实时日志：按 seq 增量拉取 /tests/{id}/logs
const loopLogs = ref<any[]>([])
let loopLogSeq = 0
let loopLogTestId = ''

// 运行中步骤快照：优先 all_steps（已完 + 进行中 + 待执行）
const loopTestSteps = computed(() => {
  const t = loopTest.value
  if (!t) return []
  const steps = (t.all_steps && t.all_steps.length) ? t.all_steps : (t.steps || [])
  return steps.slice().sort(
    (a: any, b: any) => (a.step_index ?? 0) - (b.step_index ?? 0))
})

function stepResultText(result: string) {
  const map: Record<string, string> = {
    pass: '通过', fail: '失败', skip: '跳过',
    running: '进行中', pending: '等待',
  }
  return map[String(result || '')] || (result || '-')
}

function stepRowClass({ row }: any) {
  return row.result === 'running' ? 'step-running'
    : row.result === 'pending' ? 'step-pending' : ''
}

function uploadPhaseText(p: any) {
  const map: Record<string, string> = {
    prepare: '创建设备目录', pack: '打包', transfer: '传输',
    extract: '解压', verify: 'MD5 校验', done: '完成', error: '失败',
  }
  const phase = map[String(p?.phase || '')] || p?.phase || ''
  return p?.detail ? `${phase}：${p.detail}` : phase
}

function uploadPercent(t: any) {
  const p = t?.progress?.upload_test_files || t?.progress?.upload
  return Math.max(0, Math.min(100, Number(p?.percent || 0)))
}

function clearLoopLogs() {
  loopLogs.value = []
}

async function fetchLoopLogs(testId: string) {
  if (!testId) return
  if (testId !== loopLogTestId) {
    loopLogTestId = testId
    loopLogSeq = 0
    loopLogs.value = []
  }
  try {
    const res: any = await http.get(`/tests/${testId}/logs`,
      { params: { after_seq: loopLogSeq, limit: 200 }, silent: true } as any)
    const entries = res?.logs || []
    if (!entries.length) return
    const next = loopLogs.value.slice()
    const keys = new Set(next.map((x: any) => `${x.timestamp}|${x.source}|${x.message}`))
    for (const e of entries) {
      const seq = Number(e.seq || 0)
      if (seq > loopLogSeq) loopLogSeq = seq
      const key = `${e.timestamp}|${e.source}|${e.message}`
      if (keys.has(key)) continue
      keys.add(key)
      next.push({
        timestamp: e.timestamp || '', level: e.level || 'INFO',
        source: e.source || '', message: e.message || '',
      })
    }
    loopLogs.value = next.slice(-800)
  } catch {
    // 测试对象被清理时保留已有日志
  }
}

function parseFailItems(value: any): string[] {
  if (Array.isArray(value)) return value.map((x) => String(x))
  if (!value) return []
  if (typeof value === 'string') {
    try {
      const parsed = JSON.parse(value)
      return Array.isArray(parsed) ? parsed.map((x: any) => String(x)) : [value]
    } catch {
      return [value]
    }
  }
  return []
}

function stepTagType(result: string) {
  if (result === 'pass') return 'success'
  if (result === 'fail') return 'danger'
  if (result === 'running') return 'warning'
  return 'info'
}

// 接口循环 current_step 中文映射（后端在测试阶段会写「中文名(n/总数)」，
// 其余阶段是英文状态码）。
function loopStepText(step: string): string {
  const key = String(step || '').trim()
  const map: Record<string, string> = {
    starting: '启动中', claiming_sn: '领取 Device SN', waiting_sn: '等待补号',
    writing_oem: '生成 OEM', burning_device_sn: '写入 Device SN',
    checking_device: '检查设备/OEM',
    waiting_ssh: '等待设备 SSH', waiting_flash: '等待重启刷机',
    oem_fetch: '设备拉取 OEM', oem_fetched: 'OEM 已拉取，烧录中',
    device_ready: '设备就绪，开始测试',
    waiting_unplug: '等待换板/断开', waiting_plug: '等待新板 SSH',
    waiting_next: '等待下一块板', idle: '空闲',
    oem_failed: 'OEM 检查失败', failed: '失败', paused: '已暂停', stopped: '已停止',
  }
  return map[key] || key
}

async function loadTftpStations() {
  try {
    const res: any = await http.get('/production/tftp/status', { silent: true } as any)
    const stations = res?.stations || []
    // 只保留正在刷机的工位（有文件进度或在升级阶段）
    tftpStations.value = stations.filter((s: any) =>
      Number(s.files_total || 0) > 0 && Number(s.files_done || 0) < Number(s.files_total))
  } catch {
    /* 接口不可用时保留上一帧 */
  }
}

async function refreshLoopDetail() {
  const id = loopDetail.value?.id
  if (!id) return
  try {
    const r: any = await http.get(`/interface/loop/tasks/${id}`,
      { silent: true } as any)
    loopDetail.value = r
    loopRuns.value = r?.runs || []
    const testId = r?.current_test_id
    if (testId) {
      try {
        loopTest.value = await http.get(`/tests/${testId}`,
          { silent: true } as any)
      } catch {
        // 内存中的测试可能已结束/被清理：回退历史结果，保证仍能看到步骤
        try {
          loopTest.value = await http.get(`/results/${testId}`,
            { silent: true } as any)
        } catch {
          loopTest.value = null
        }
      }
      await fetchLoopLogs(testId)
    } else {
      loopTest.value = null
    }
  } catch {
    // 保留上一帧
  }
}

async function openLoopDetail(row: any) {
  loopDetail.value = row
  loopRuns.value = []
  loopTest.value = null
  loopLogs.value = []
  loopLogSeq = 0
  loopLogTestId = ''
  loopDetailVisible.value = true
  await refreshLoopDetail()
  if (loopDetailTimer) clearInterval(loopDetailTimer)
  loopDetailTimer = setInterval(refreshLoopDetail, 2000)
}

function stopLoopDetail() {
  if (loopDetailTimer) {
    clearInterval(loopDetailTimer)
    loopDetailTimer = null
  }
  loopDetailVisible.value = false
}

function openLoopTest(row: any) {
  if (!row?.current_test_id) {
    ElMessage.info('当前没有进行中的接口测试')
    return
  }
  router.push(`/test-run/${row.current_test_id}`)
}

function loopStatusText(s: string) {
  return ({ running: '运行中', pausing: '暂停中', paused: '已暂停',
    stopped: '已停止', error: '异常' } as Record<string, string>)[s] || (s || '-')
}
function loopTagType(s: string) {
  if (s === 'running') return 'success'
  if (s === 'pausing') return 'warning'
  if (s === 'paused') return 'warning'
  if (s === 'stopped') return 'info'
  return 'danger'
}
async function loadLoopTasks() {
  try {
    const r: any = await http.get('/interface/loop/tasks', { silent: true } as any)
    loopTasks.value = r?.items || []
  } catch {
    // 接口不可用时保留上一帧，避免表格闪空
  }
  // 刷机进展与循环任务同频刷新
  await loadTftpStations()
}
async function loopDefective(row: any) {
  try {
    await ElMessageBox.confirm(
      `将工位 ${row.name || row.station_no}（${row.station_ip}）的当前产品标记为不良品？\n` +
      '当前 SN 会标记为 defective 不再复用，随后使用工单下一个 SN 创建新任务。',
      '确认不良品',
      { type: 'warning', confirmButtonText: '标记不良品', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    const r: any = await http.post(`/interface/loop/tasks/${row.id}/failure-action`,
      { action: 'defective' })
    ElMessage.success(`已标记不良品，新任务 SN=${r?.current_device_sn || '待领取'}`)
    await loadLoopTasks()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '标记失败')
  }
}

async function loopForceRelease(row: any) {
  try {
    const { value } = await ElMessageBox.prompt(
      `强制释放工位 ${row.name || row.station_no}（${row.station_ip}）的 SN？\n` +
      `当前 SN：${row.current_device_sn}\n` +
      '只用于设备损坏/已确认空白板等无法自动证明“未烧录”的场景；释放后该 SN 可再次烧录。',
      '强制释放 SN',
      {
        type: 'warning',
        confirmButtonText: '确认释放',
        cancelButtonText: '取消',
        inputPlaceholder: '释放原因（必填）',
        inputValidator: (v: string) => !!(v && v.trim()) || '请填写释放原因',
      },
    )
    const r: any = await http.post(
      `/interface/loop/tasks/${row.id}/release-claim`,
      { confirm: true, reason: value, operator: 'web', device_sn: row.current_device_sn },
    )
    const d = r?.data || r || {}
    ElMessage.success(`已释放 ${d.device_sn || row.current_device_sn}（原状态 ${d.previous_status || '-'}）`)
    await loadLoopTasks()
  } catch (e: any) {
    if (e === 'cancel' || e === 'close') return
    ElMessage.error(e?.response?.data?.detail || e?.message || '释放失败')
  }
}

async function loopDelete(row: any) {
  try {
    await ElMessageBox.confirm(
      `删除工位 ${row.name || row.station_no}（${row.station_ip}）的循环任务？\n` +
      '任务配置和轮次记录会被清空；已经测试过的 SN 保持占用、不能再复用；SSH 后 OEM 检查失败或从未跑出结果的会释放。',
      '确认删除',
      {
        type: 'warning',
        confirmButtonText: '删除',
        confirmButtonClass: 'el-button--danger',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }
  try {
    await http.delete(`/interface/loop/tasks/${row.id}`)
    ElMessage.success('任务已删除，数据已清空')
    if (loopDetailVisible.value && loopDetail.value?.id === row.id) {
      loopDetailVisible.value = false
    }
    await loadLoopTasks()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '删除失败')
  }
}

async function loopAction(row: any, action: string) {
  if (action === 'stop') {
    try {
      await ElMessageBox.confirm(
        `停止工位 ${row.name || row.station_no} 的接口循环任务？`, '确认',
        { type: 'warning' })
    } catch { return }
  }
  try {
    await http.post(`/interface/loop/tasks/${row.id}/${action}`, {})
    ElMessage.success(action === 'stop' ? '已停止' :
      action === 'pause' ? '已请求暂停' : '已恢复')
    await loadLoopTasks()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '操作失败')
  }
}
const currentInteraction = ref<any>(null)
const oemVisible = ref(false)
const oemDeviceIp = ref('')
const pendingStartAfterOem = ref(false)
let oemDoneHandled = false
// SE13 与 SM13 同为 cv84x6，走同一套流程（DTS 固定、静态连续测试、选号烧录）
const isCv84x6Line = computed(() => currentLine.value === 'X2' || currentLine.value === 'SM13')

// 当前设备 DTS（选中单台 SE13 时读取，用于开始测试旁展示）
const deviceDts = ref('')

// ===== 静态产线自动模式 =====
const autoMode = ref(false)
const autoBusy = ref(false)
const autoState = ref('')
const autoTestedCount = ref(0)
const autoResultVisible = ref(false)
const autoResult = ref<any>(null)
const autoBlockedIps = ref<Record<string, boolean>>({})
const autoMissingIps = ref<Record<string, number>>({})
const selectedProfileDts = ref('')
// 选号烧录的默认产品类型：按当前产品线取（SM13=0x16，SE13=0x01），
// 选了模板时以模板为准；不能用 autoMode 门控，否则手动流程会默认成 SE13
const oemDefaultProductType = computed(() =>
  selectedProfileProductType.value || (currentLine.value === 'SM13' ? '0x16' : '0x01'))
const selectedProfileProductType = ref('')
const selectedProfileModuleType = ref('')

// ===== DTS 配置（开始测试前固定） =====
// 固定 DTS 按产品线分开存储：SE13 与 SM13 的 DTS 命名不同，不能互相沿用
const dtsStorageKey = (line: string = currentLine.value) => `ifaceFixedDts_${line}`
// 兼容旧版本：v2.1.1 之前固定 DTS 存的是全局 key ifaceFixedDts，升级后迁移到 SE13 线
function readFixedDts(line: string = currentLine.value): string {
  let v = (localStorage.getItem(dtsStorageKey(line)) || '').trim()
  if (!v && line === 'X2') {
    const legacy = (localStorage.getItem('ifaceFixedDts') || '').trim()
    if (legacy) {
      try { localStorage.setItem(dtsStorageKey(line), legacy) } catch {}
      v = legacy
    }
  }
  return v
}
const dtsConfigVisible = ref(false)
const fixedDtsType = ref(readFixedDts())
const dtsGroups = ref<Record<string, string[]>>({})
const dtsDefault = ref('')
// DTS 选项按产品线过滤：SM13 只显示 sm13v1 组，避免误选 SE13 的 DTS
const dtsGroupsShown = computed<Record<string, string[]>>(() => {
  const all = dtsGroups.value || {}
  if (currentLine.value !== 'SM13') return all
  const out: Record<string, string[]> = {}
  for (const [k, v] of Object.entries(all)) {
    if (k.toLowerCase().includes('sm13')) out[k] = v
  }
  return Object.keys(out).length ? out : all
})
const dtsConfirming = ref(false)
const dtsSwitchOnConfirm = ref(true)
// 本次会话是否已确认过 DTS（localStorage 有值即视为已固定）
const dtsEverConfirmed = ref(!!readFixedDts())
// 实际使用的 DTS：固定值优先，其次配置文件模板
const effectiveDts = computed(() => fixedDtsType.value || selectedProfileDts.value)

// 打开 DTS 弹窗时，若已选单台设备则读取其当前 DTS（参考 OEM 弹窗逻辑）
watch(dtsConfigVisible, async (visible) => {
  if (visible && isCv84x6Line.value && selectedDevices.value.length === 1) {
    await refreshDeviceDts()
  }
})

async function loadDtsRules() {
  try {
    const r: any = await http.get('/oem/rules', { silent: true } as any)
    dtsGroups.value = r?.dts_groups || {}
    // 默认 DTS 按产品线取，SM13 不能沿用 SE13 的 DTS 名
    const lineKey = currentLine.value === 'X2' ? 'SE13' : currentLine.value
    const byLine = r?.default_dts_by_line || {}
    dtsDefault.value = byLine[lineKey] || r?.default_dts || ''
    if (!fixedDtsType.value) fixedDtsType.value = dtsDefault.value
    if (fixedDtsType.value) dtsEverConfirmed.value = true
  } catch (e) {}
}

async function confirmDtsConfig() {  if (!fixedDtsType.value) {
    ElMessage.warning('请选择 DTS_TYPE')
    return
  }
  localStorage.setItem(dtsStorageKey(), fixedDtsType.value)
  dtsEverConfirmed.value = true
  if (dtsSwitchOnConfirm.value && selectedDevices.value.length === 1) {
    dtsConfirming.value = true
    try {
      const r: any = await http.post('/oem/dts', {
        device_ip: selectedDevices.value[0].ip,
        dts_type: fixedDtsType.value,
      })
      if (!r?.success) throw new Error(r?.output || '切换失败')
      deviceDts.value = fixedDtsType.value
    } catch (e: any) {
      ElMessage.error('DTS 切换失败: ' + (e?.detail || e?.message || '未知错误'))
      dtsConfirming.value = false
      return
    } finally {
      dtsConfirming.value = false
    }
  }
  dtsConfigVisible.value = false
  ElMessage.success(`已固定 DTS：${fixedDtsType.value}`)
  startAutoIfReady()
}
let autoTimer: any = null
let autoClusterId = ''
let autoOemInfo: any = null
let lastStartError = ''
let autoOemResolve: ((v: any) => void) | null = null
let autoResultResolve: (() => void) | null = null
let autoSession = 0

function openOem() {
  if (selectedDevices.value.length !== 1) {
    ElMessage.warning('OEM 烧录请只勾选 1 台设备')
    return
  }
  oemDeviceIp.value = selectedDevices.value[0].ip
  oemVisible.value = true
}

// 用户取消/关闭烧录弹窗时，不启动测试并给出提示
watch(oemVisible, (visible) => {
  if (visible) return
  const wasPending = pendingStartAfterOem.value
  pendingStartAfterOem.value = false
  if (autoOemResolve) {
    const resolve = autoOemResolve
    autoOemResolve = null
    resolve(null)
  }
  if (wasPending && !oemDoneHandled) {
    ElMessage.info('已取消 OEM 烧录，测试未启动')
  }
  oemDoneHandled = false
})

// 烧录成功：若本次是从「开始测试」进来的，烧录完成后自动启动
async function onOemDone(payload?: any) {
  const shouldStart = pendingStartAfterOem.value
  oemDoneHandled = true
  pendingStartAfterOem.value = false
  oemVisible.value = false
  if (autoOemResolve) {
    const resolve = autoOemResolve
    autoOemResolve = null
    resolve(payload || null)
  }
  refreshDeviceDts()
  if (payload?.skipped) {
    ElMessage.info('已跳过烧录，直接开始接口测试')
  }
  if (shouldStart) await doStartCluster()
}

function autoActive(session: number) {
  return autoMode.value && session === autoSession
}

// 静态模式默认自动测试：不再提供「自动模式」开关，条件满足即启动
function startAutoIfReady() {
  if (dhcpEnabled.value || !isCv84x6Line.value || autoMode.value) return
  if (!currentTestType.value.startsWith('se13') && !currentTestType.value.startsWith('sm13')) return
  if (!selectedProfileName.value) {
    autoState.value = '请先选择配置模板'
    return
  }
  // DTS 默认按产品线/profile 自动取，不再要求工人先弹窗确认
  if (!effectiveDts.value) {
    autoState.value = '未配置 DTS'
    return
  }
  // 已有运行中的测试时先不恢复，避免同 IP 集群冲突
  if (activeClusters.value.some((c: any) => c.status === 'running')) {
    autoState.value = '已有测试在运行，停止后可恢复连续测试'
    return
  }
  autoSession++
  autoMode.value = true
  autoState.value = '准备扫描…'
  scheduleAuto(500)
}

function stopAutoMode(msg = '已停止') {
  autoSession++
  autoMode.value = false
  autoState.value = msg
  if (autoTimer) { clearTimeout(autoTimer); autoTimer = null }
  if (autoOemResolve) { const r = autoOemResolve; autoOemResolve = null; r(null) }
  oemVisible.value = false
  if (autoResultResolve) { const r = autoResultResolve; autoResultResolve = null; r() }
  autoResultVisible.value = false
  autoBusy.value = false
}

function scheduleAuto(ms = 8000) {
  if (!autoMode.value) return
  if (autoTimer) clearTimeout(autoTimer)
  autoTimer = setTimeout(() => { autoLoop() }, ms)
}

async function autoLoop() {
  if (!autoMode.value || autoBusy.value || autoResultVisible.value) return
  const session = autoSession
  autoBusy.value = true
  try {
    autoState.value = '扫描中…'
    const devices = await scanRangeSilent(session)
    if (!autoActive(session)) return

    // 已测设备连续 3 轮扫描缺失才解除屏蔽（避免单次丢包导致重复烧号）
    const present = new Set(devices.map((d: any) => d.ip))
    for (const ip of Object.keys(autoBlockedIps.value)) {
      if (present.has(ip)) {
        delete autoMissingIps.value[ip]
        continue
      }
      autoMissingIps.value[ip] = (autoMissingIps.value[ip] || 0) + 1
      if (autoMissingIps.value[ip] >= 3) {
        delete autoBlockedIps.value[ip]
        delete autoMissingIps.value[ip]
      }
    }

    const singleIp = scanForm.startIp.trim() === scanForm.endIp.trim()
    const candidates = devices.filter((d: any) =>
      !autoBlockedIps.value[d.ip] &&
      (singleIp || d.device_type === 'SE13' || String(d.chip_model || '').toLowerCase().includes('cv84x6'))
    )
    if (!candidates.length) {
      const unknown = devices.filter((d: any) => !d.device_type)
      autoState.value = unknown.length
        ? `发现 ${unknown.length} 台未识别设备（${unknown.map((d: any) => d.ip).join(', ')}），已跳过`
        : '等待设备接入…'
      return
    }
    await autoRunDevice(candidates[0], session)
  } catch (e: any) {
    if (autoActive(session)) {
      autoState.value = '异常：' + (e?.detail || e?.message || '未知错误')
    }
  } finally {
    autoBusy.value = false
    if (autoActive(session) && !autoResultVisible.value) scheduleAuto(3000)
  }
}

function ipToNum(ip: string): number | null {
  const parts = String(ip || '').trim().split('.').map(Number)
  if (parts.length !== 4 || parts.some(n => !Number.isInteger(n) || n < 0 || n > 255)) return null
  return (((parts[0] << 24) >>> 0) + (parts[1] << 16) + (parts[2] << 8) + parts[3]) >>> 0
}

async function scanRangeSilent(session: number): Promise<any[]> {
  const startNum = ipToNum(scanForm.startIp)
  const endNum = ipToNum(scanForm.endIp)
  if (startNum === null || endNum === null) throw new Error('IP 格式无效')
  if (endNum < startNum) throw new Error('结束 IP 小于起始 IP')
  const total = endNum - startNum + 1
  if (total > 65535) throw new Error('IP 范围过大（最多 65535 个）')

  const out: any[] = []
  const batchSize = 50
  const batches = Math.ceil(total / batchSize)
  for (let b = 0; b < batches; b++) {
    if (!autoActive(session)) break
    const batchStart = startNum + b * batchSize
    const batchEnd = Math.min(batchStart + batchSize - 1, endNum)
    const ips: string[] = []
    for (let i = batchStart; i <= batchEnd; i++) {
      ips.push(`${(i >>> 24) & 0xff}.${(i >>> 16) & 0xff}.${(i >>> 8) & 0xff}.${i & 0xff}`)
    }
    const res: any = await http.post('/devices/network/scan', { ips, light: total === 1 },
      { timeout: 120000, silent: true } as any)
    out.push(...(res.devices || []))
  }
  return out
}

function openOemForAuto(ip: string): Promise<any> {
  return new Promise(resolve => {
    autoOemResolve = resolve
    oemDeviceIp.value = ip
    oemVisible.value = true
  })
}

async function autoRunDevice(dev: any, session: number) {
  if (!autoActive(session)) return
  if (!selectedProfileName.value) {
    stopAutoMode('未选择配置模板，自动模式停止')
    return
  }
  if (testCases.value.length && enabledCount.value === 0) {
    stopAutoMode('请至少选择一个测试项，自动模式停止')
    return
  }

  const failAndWait = async (stepMsg: string) => {
    if (!autoActive(session)) return
    autoResult.value = {
      success: false, ip: dev.ip,
      sn0: autoOemInfo?.sn0 || '-', sn1: autoOemInfo?.sn1 || '-',
      mac0: autoOemInfo?.mac0 || '-', mac1: autoOemInfo?.mac1 || '-',
      failedSteps: [stepMsg],
    }
    autoResultVisible.value = true
    await new Promise<void>(resolve => { autoResultResolve = resolve })
    if (!autoActive(session)) return
    autoBlockedIps.value[dev.ip] = true
    autoTestedCount.value++
    autoResult.value = null
  }

  autoState.value = `${dev.ip}：切换 DTS…`
  if (effectiveDts.value) {
    try {
      const r: any = await http.post('/oem/dts',
        { device_ip: dev.ip, dts_type: effectiveDts.value },
        { timeout: 120000, silent: true } as any)
      if (!r?.success) throw new Error(r?.output || '切换失败')
    } catch (e: any) {
      await failAndWait('DTS 切换失败：' + (e?.detail || e?.message || '未知错误'))
      return
    }
    if (!autoActive(session)) return
  }

  autoState.value = `${dev.ip}：等待选择 SN/MAC 并烧录 OEM…`
  autoOemInfo = await openOemForAuto(dev.ip)
  if (!autoActive(session)) return
  if (!autoOemInfo) {
    stopAutoMode('已取消 OEM 烧录，自动模式暂停')
    ElMessage.info('已取消 OEM 烧录，自动模式暂停')
    return
  }

  autoState.value = `${dev.ip}：接口测试中…`
  selectedDevices.value = [dev]
  const cid = await doStartCluster()
  if (!autoActive(session)) return
  if (!cid) {
    await failAndWait('测试启动失败：' + (lastStartError || '未知错误'))
    return
  }
  autoClusterId = cid
  const detail = await waitClusterDone(cid, session)
  if (!autoActive(session)) return

  autoResult.value = buildAutoResult(detail, dev, autoOemInfo)
  autoResultVisible.value = true
  await new Promise<void>(resolve => { autoResultResolve = resolve })
  if (!autoActive(session)) return

  autoBlockedIps.value[dev.ip] = true
  autoTestedCount.value++
  autoClusterId = ''
  autoOemInfo = null
  autoResult.value = null
}

async function waitClusterDone(id: string, session: number): Promise<any> {
  const deadline = Date.now() + 3 * 3600 * 1000
  let errors = 0
  while (Date.now() < deadline) {
    if (!autoActive(session)) return { status: 'stopped', nodes: [], summary: {} }
    await new Promise(r => setTimeout(r, 3000))
    if (!autoActive(session)) return { status: 'stopped', nodes: [], summary: {} }
    try {
      const d: any = await http.get(`/tests/cluster/${id}`, { silent: true } as any)
      errors = 0
      if (['completed', 'failed', 'stopped'].includes(d.status)) return d
    } catch (e) {
      errors++
      if (errors >= 5) {
        return { status: 'failed', nodes: [], summary: {}, error_message: '状态查询连续失败' }
      }
    }
  }
  return { status: 'failed', nodes: [], summary: {}, error_message: '等待超时' }
}

function buildAutoResult(detail: any, dev: any, oem: any) {
  const nodes = detail.nodes || []
  const node = nodes.find((n: any) => n.device_ip === dev.ip) || nodes[0] || {}
  const failedSteps: string[] = []
  for (const s of (node.steps || [])) {
    if (s.result && s.result !== 'pass' && s.result !== 'skip') {
      failedSteps.push(s.step_label || s.step_name || '')
    }
  }
  if (!failedSteps.length && detail.error_message) failedSteps.push(detail.error_message)
  if (!failedSteps.length && detail.status !== 'completed') {
    const statusText: Record<string, string> = {
      failed: '测试未通过', stopped: '测试已停止', unknown: '状态未知',
    }
    failedSteps.push(statusText[detail.status] || '测试未通过')
  }
  return {
    success: detail.status === 'completed' && failedSteps.length === 0,
    ip: dev.ip,
    sn0: oem?.sn0 || '-', sn1: oem?.sn1 || '-',
    mac0: oem?.mac0 || '-', mac1: oem?.mac1 || '-',
    failedSteps,
  }
}

function continueAutoFromResult() {
  autoResultVisible.value = false
  const r = autoResultResolve; autoResultResolve = null
  if (r) r()
  autoState.value = '结果已确认，继续扫描…'
}

function exitAutoFromResult() {
  autoResultVisible.value = false
  const r = autoResultResolve; autoResultResolve = null
  if (r) r()
  stopAutoMode('已退出自动模式')
}

// 清除已测记录：同一块板留在工位时，可手动重新测试
function resetAutoTested() {
  autoBlockedIps.value = {}
  autoMissingIps.value = {}
  autoTestedCount.value = 0
  autoState.value = '已重置，重新扫描…'
}

function deviceIpOf(testId: string): string {
  for (const c of activeClusters.value) {
    for (const n of (c.nodes || [])) {
      if (n.test_id === testId) return n.device_ip || ''
    }
  }
  return ''
}

async function pollInteractions() {
  if (currentInteraction.value) return
  if (!activeClusters.value.some(c => c.status === 'running')) return
  try {
    const res: any = await http.get('/tests/interactions/pending')
    const list = res.interactions || []
    const mine = list.find((i: any) => !!deviceIpOf(i.test_id))
    if (mine) {
      const ip = deviceIpOf(mine.test_id)
      currentInteraction.value = { ...mine, message: `设备 ${ip}：${mine.message}` }
    }
  } catch (e) {}
}

async function onInteractionResponse(action: string, value?: string) {
  const req = currentInteraction.value
  currentInteraction.value = null
  if (!req) return
  try {
    await testApi.sendInteraction(req.test_id, { action, value })
  } catch (e) {}
  setTimeout(pollInteractions, 500)
}

function applyScanRange() {
  if (dhcpEnabled.value) {
    scanForm.startIp = '10.80.40.1'
    scanForm.endIp = '10.80.40.254'
  } else {
    scanForm.startIp = '192.168.150.1'
    scanForm.endIp = '192.168.150.1'
  }
}

watch(dhcpEnabled, (v) => {
  localStorage.setItem('ifaceDhcp', v ? '1' : '0')
  if (v && autoMode.value) stopAutoMode('DHCP 模式已开启，自动测试停止')
  applyScanRange()
  if (!v) startAutoIfReady()
  ElMessage.info(v ? 'DHCP 模式：动态网段 10.80.40.1~.254' : '静态模式：只扫描 192.168.150.1，已自动开始连续测试')
})

onMounted(async () => {
  applyScanRange()
  await fetchTestCases()
  await loadExistingClusters()
  await loadLoopTasks()
  loopTimer = setInterval(loadLoopTasks, 3000)
  await loadDtsRules()
  // 产测码/配置文件已经带 DTS，进页面不再自动弹窗要求工人固定
  startAutoIfReady()
  interactionTimer = setInterval(pollInteractions, 2000)
})

// keep-alive 下再次进入页面时 onMounted 不会触发，需在 onActivated 补一次
onActivated(async () => {
  await loadExistingClusters()
  await loadLoopTasks()
  if (!loopTimer) loopTimer = setInterval(loadLoopTasks, 3000)
  if (isCv84x6Line.value) await loadDtsRules()
  startAutoIfReady()
})

// 产品线切换时更新默认 test_type 并重新加载
watch(currentLine, (line) => {
  // 自动连续测试是 cv84x6 线专属，切走后先停，避免在不可见时仍在扫描
  if (autoMode.value) stopAutoMode('产品线已切换，自动测试已停止')
  const newType = plConfig.value.testTypes[0] || 'se9_interface_test'
  const newModel = productModelOf(line)
  currentProductModel.value = newModel   // 始终同步产品型号
  // 清空上一条产品线的 profile 派生状态，避免 DTS / OEM 产品类型串线
  selectedProfileName.value = ''
  selectedProfileDts.value = ''
  selectedProfileProductType.value = ''
  selectedProfileModuleType.value = ''
  deviceDts.value = ''
  // 固定 DTS 按产品线隔离，切产品线后重新载入本线的固定值
  fixedDtsType.value = (localStorage.getItem(dtsStorageKey(line)) || '').trim()
  dtsEverConfirmed.value = !!fixedDtsType.value
  if (currentTestType.value !== newType) {
    currentTestType.value = newType
    testCases.value = []
    fetchTestCases()
  }
  // 切到 SE13 / SM13 时按当前线取默认 DTS，不自动弹窗
  if (isCv84x6Line.value) loadDtsRules()
})

onDeactivated(() => {
  if (loopTimer) { clearInterval(loopTimer); loopTimer = null }
  stopAutoMode('页面已离开')
})

onUnmounted(() => {
  if (refreshTimer) clearInterval(refreshTimer)
  if (detailRefreshTimer) clearInterval(detailRefreshTimer)
  if (interactionTimer) clearInterval(interactionTimer)
  if (loopTimer) clearInterval(loopTimer)
  stopLoopDetail()
  stopAutoMode('页面已关闭')
})

watch(detailVisible, (visible) => {
  if (visible) {
    detailRefreshTimer = setInterval(refreshNodeDetail, 3000)
  } else {
    if (detailRefreshTimer) clearInterval(detailRefreshTimer)
    detailRefreshTimer = null
  }
})

watch(activeTab, (tab) => {
  if (!selectedNode.value) return
  if (tab === 'syslog') {
    fetchNodeSyslog(selectedNode.value.test_id)
  }
})

// 选中设备后加载测试项目
watch(selectedDevices, (devices) => {
  if (devices.length > 0 && !testCases.value.length) {
    fetchTestCases()
  }
  refreshDeviceDts()
})

async function refreshDeviceDts() {
  if (!isCv84x6Line.value || selectedDevices.value.length !== 1) {
    deviceDts.value = ''
    return
  }
  try {
    const info: any = await http.get('/oem/device-info', {
      params: { device_ip: selectedDevices.value[0].ip },
      silent: true,
    } as any)
    deviceDts.value = info?.dts_type || ''
  } catch (e) {
    deviceDts.value = ''
  }
}

// 测试项目中英文映射
const caseLabelMap: Record<string, string> = {
  burn_emmc: '烧录eMMC',
  chip_type_check: '芯片型号检查',
  ddr_size_check: 'DDR容量检查',
  firmware_version_check: '固件版本检查',
  upload_test_files: '上传测试文件',
  burn_oem: '烧录OEM',
  led_check: 'LED检查',
  hdmi_check: 'HDMI检查',
  hdmi_camera_check: 'HDMI自动识别',
  i2c_pmbus_check: 'I2C回环（PMBus）',
  i2c_rtc_check: 'I2C回环（RTC）',
  uart_loopback_check: 'UART1自回环',
  can_loopback_check: 'CAN回环',
  fan_tach_check: '风扇转速',
  pcie_loopback_check: 'PCIE回环',
  usb1_uart0_loopback_check: 'USB1+UART0回环',
  usb0_rtc_uart_loopback_check: 'USB0+RTC UART回环',
  phoenix_check: '凤凰端子检查',
  power_key_check: '电源键检查',
  reset_key_check: '复位键检查',
  rtc_cell_check: 'RTC电池检查',
  audio_check: '音频检查',
  sdcard_check: 'SD卡检测',
  audio_digital_loopback_check: '音频数字回环',
  usb_check: 'USB检查',
  drive_check: '硬盘检查',
  eth_check: '以太网检查',
  '4g_check': '4G检查',
  '5g_check': '5G检查',
  wifi_check: 'WiFi检查',
  bluetooth_check: '蓝牙检查',
  emmc_check: 'eMMC检查',
  burn_board_sn: '烧录主板SN',
  burn_device_sn: '烧录设备SN',
  burn_sn: '烧录SN',
  burn_mac: '烧录MAC',
  set_interface_flag: '设置接口标志',
  remove_test_files: '清理测试文件',
  rs232_check: 'RS232检查',
  rs485_check: 'RS485检查',
  io_check: 'IO检查',
  can_check: 'CAN检测',
  ssd_check: 'SSD检测',
}

async function fetchTestCases() {
  try {
    const res: any = await http.get(`/test-types/${currentTestType.value}/cases`)
    const cases = res.cases || []
    testCases.value = cases
      .filter((c: any) => c.name !== 'burn_sn' && c.name !== 'burn_mac')
      .map((c: any) => ({
        ...c,
        label: caseLabelMap[c.name] || c.label || c.name,
      }))
  } catch (e) {}
  // 同时加载 profile 列表
  loadProfiles()
}

async function loadProfiles() {
  try {
    const res: any = await configApi.listProfiles()
    profiles.value = res.profiles || []
  } catch (e) {}
}

async function onProfileSelect(name: string) {
  if (!name) {
    selectedProfileDts.value = ''
    selectedProfileProductType.value = ''
    selectedProfileModuleType.value = ''
    return
  }
  try {
    const res: any = await configApi.getProfile(name)
    selectedProfileDts.value = res.dts_type || ''
    selectedProfileProductType.value = res.product_type || ''
    selectedProfileModuleType.value = res.module_type || ''
    if (!testCases.value.length) {
      await fetchTestCases()
      if (!testCases.value.length) {
        ElMessage.error('测试项目加载失败，无法应用配置模板')
        return
      }
    }
    const opts = res.test_options || {}

    // 从 profile 中读取 test_type 和 product_model，切换测试类型
    const profileTestType = res.test_type || currentTestType.value
    const profileProductModel = res.product_model || currentProductModel.value
    const typeChanged = profileTestType !== currentTestType.value
    if (typeChanged) {
      currentTestType.value = profileTestType
      currentProductModel.value = profileProductModel
      selectedProfileName.value = name  // 先设值，避免 fetchTestCases 里清空
      await fetchTestCases()  // 重新加载新 test_type 的用例列表
      // fetchTestCases 之后 testCases 已更新，重新应用 profile 选项
    }

    if (Object.keys(opts).length === 0) {
      ElMessage.info('该配置暂无测试选项')
      return
    }
    // 将 profile 的测试选项应用到 UI checkbox，并持久化到后端
    for (const c of testCases.value) {
      const enabled = opts.hasOwnProperty(c.name) ? !!opts[c.name] : false
      if (c.enabled !== enabled) {
        c.enabled = enabled
        await http.put(`/test-types/${currentTestType.value}/cases/${c.name}`, { enabled })
      }
    }
    ElMessage.success(`已应用「${name}」(${currentTestType.value})`)
    startAutoIfReady()
  } catch (e) {
    ElMessage.error('加载配置测试选项失败')
  }
}

async function onCaseToggle(c: any, enabled: boolean) {
  try {
    await http.put(`/test-types/${currentTestType.value}/cases/${c.name}`, { enabled })
    c.enabled = enabled
  } catch (e) {
    // API 失败则不更新 UI
  }
}

async function toggleAllCases(enabled: boolean) {
  for (const c of testCases.value) {
    if (c.enabled !== enabled) {
      await onCaseToggle(c, enabled)
    }
  }
}

async function loadExistingClusters() {
  try {
    const res = await http.get('/tests/cluster')
    const clusters = (res as any).clusters || []
    const ifaceClusters = clusters.filter((c: any) =>
      (c.test_type === currentTestType.value || c.test_type === 'se9_interface_test' || c.test_type === 'evb_interface_test' || c.test_type === 'se13_interface_test' || c.test_type === 'sm13_interface_test') && (c.status === 'running' || c.status === 'interrupted' || c.status === 'completed' || c.status === 'failed')
    )
    for (const c of ifaceClusters) {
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
      } catch (e: any) {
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
    ElMessage.success(`扫描完成，发现 ${discoveredDevices.value.length} 台设备`)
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
  if (testCases.value.length && enabledCount.value === 0) {
    ElMessage.warning('请至少选择一个测试项')
    return
  }
  if (autoMode.value) {
    ElMessage.warning('自动模式运行中，请先关闭「自动模式」再手动开始测试')
    return
  }
  // SE13：只有完全取不到 DTS 时才需要人工配置；profile/默认值可直接使用
  if (isCv84x6Line.value && !effectiveDts.value) {
    ElMessage.warning('未配置 DTS')
    dtsConfigVisible.value = true
    return
  }

  // SE13：勾选「烧录OEM」时，先选号烧录，成功后再启动测试
  const burnOemCase = testCases.value.find((c: any) => c.name === 'burn_oem')
  if (isCv84x6Line.value && burnOemCase?.enabled) {
    if (selectedDevices.value.length !== 1) {
      ElMessage.warning('OEM 烧录一次仅支持 1 台设备；批量测试请取消勾选「烧录OEM」')
      return
    }
    pendingStartAfterOem.value = true
    openOem()
    return
  }

  await doStartCluster()
}

async function doStartCluster() {
  starting.value = true
  lastStartError = ''
  let createdId = ''
  try {
    // 清理同一 IP 的残留集群（pending / interrupted），避免复测被
    // “以下设备已有进行中的测试”拦截（服务重启会留下 interrupted 记录）
    try {
      const list: any = await http.get('/tests/cluster', { silent: true } as any)
      for (const c of (list.clusters || [])) {
        if (c.status !== 'pending' && c.status !== 'interrupted') continue
        let nodes: any[] = []
        try {
          const detail: any = await http.get(`/tests/cluster/${c.cluster_id}`, { silent: true } as any)
          nodes = detail.nodes || []
        } catch (e) { continue }
        const ips = nodes.map((n: any) => n.device_ip)
        if (ips.some((ip: string) => selectedDevices.value.some((d: any) => d.ip === ip))) {
          await http.delete(`/tests/cluster/${c.cluster_id}`, { silent: true } as any)
          ElMessage.info(`已清理残留集群 ${c.cluster_id}（${c.status}）`)
        }
      }
    } catch (e) { /* 清理失败不阻塞正式创建 */ }

    // SE13：固定了 DTS 时，启动前逐台切换，确保每台设备 DTS 一致
    if (isCv84x6Line.value && fixedDtsType.value) {
      for (const d of selectedDevices.value) {
        try {
          const r: any = await http.post('/oem/dts',
            { device_ip: d.ip, dts_type: fixedDtsType.value },
            { timeout: 120000, silent: true } as any)
          if (!r?.success) throw new Error(r?.output || '切换失败')
        } catch (e: any) {
          throw new Error(`DTS 切换失败 ${d.ip}: ${e?.detail || e?.message || '未知错误'}`)
        }
      }
    }
    const testOptions = currentTestOptions()
    const devices = selectedDevices.value.map((d: any) => ({
      ip: d.ip,
      params: Object.keys(testOptions).length ? { test_options: testOptions } : {},
    }))
    const res: any = await http.post('/tests/cluster', {
      test_type: currentTestType.value,
      product_model: currentProductModel.value,
      devices,
      write_oem: clusterParams.writeOem,
      oem_profile: selectedProfileName.value || null,
    })

    createdId = res.cluster_id
    await http.post(`/tests/cluster/${res.cluster_id}/start`)

    const detail: any = await http.get(`/tests/cluster/${res.cluster_id}`)
    activeClusters.value.push({
      clusterId: res.cluster_id,
      testType: currentTestType.value,
      status: 'running',
      nodes: detail.nodes || [],
      summary: detail.summary || { total: 0, completed: 0, failed: 0, running: 0 },
    })

    ElMessage.success(`接口测试已启动: ${res.cluster_id}`)

    if (!refreshTimer) {
      refreshTimer = setInterval(refreshAllClusters, 5000)
    }
    return res.cluster_id
  } catch (e: any) {
    // 创建成功但启动失败：清理残留的 pending 集群，避免后续被判为冲突
    if (createdId) {
      try { await http.delete(`/tests/cluster/${createdId}`, { silent: true } as any) } catch (err) {}
    }
    lastStartError = e?.detail || e?.message || '未知错误'
    ElMessage.error('启动失败: ' + lastStartError)
    return ''
  } finally {
    starting.value = false
  }
}

async function stopCluster() {
  if (autoMode.value) stopAutoMode('测试已停止，自动模式暂停')
  // 停止所有运行中的集群
  for (const cluster of activeClusters.value) {
    if (cluster.status === 'running') {
      try {
        await http.post(`/tests/cluster/${cluster.clusterId}/stop`)
      } catch (e) {}
    }
  }
  if (refreshTimer) clearInterval(refreshTimer)
  refreshTimer = null
  ElMessage.warning('测试已停止')
}

async function refreshAllClusters() {
  const stillActive: ActiveCluster[] = []
  for (const cluster of activeClusters.value) {
    try {
      const res: any = await http.get(`/tests/cluster/${cluster.clusterId}`)
      const status = res.status
      if (status === 'completed' || status === 'failed' || status === 'stopped') {
        continue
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
  if (stillActive.length === 0 && refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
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
  } catch (e) {}
}

async function resumeCluster(clusterId: string) {
  const cluster = activeClusters.value.find(c => c.clusterId === clusterId)
  if (!cluster) return
  cluster._resuming = true
  try {
    await http.post(`/tests/cluster/${clusterId}/resume`)
    ElMessage.success('监控已恢复')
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

async function fetchNodeSyslog(testId: string) {
  try {
    const res: any = await http.get(`/results/${testId}/syslog`)
    const rawLines = res.lines || []
    nodeSyslogs.value = mapLogLines(rawLines, 'syslog')
  } catch (e) {}
}

async function fetchNodeSteps(testId: string) {
  try {
    const res: any = await http.get(`/results/${testId}`)
    nodeSteps.value = res.steps || []
  } catch (e) {}
}

async function viewNodeDetail(node: any) {
  selectedNode.value = node
  detailVisible.value = true
  activeTab.value = 'syslog'
  await fetchNodeSyslog(node.test_id)
  await fetchNodeSteps(node.test_id)
}

function refreshNodeDetail() {
  if (!selectedNode.value || !detailVisible.value) return
  const testId = selectedNode.value.test_id
  if (activeTab.value === 'syslog') {
    fetchNodeSyslog(testId)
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
</script>

<style scoped>
.cluster-view {
  max-width: 1400px;
  margin: 0 auto;
}
.page-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.page-title {
  font-size: 24px;
  margin-bottom: 0;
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
.node-body {
  font-size: 12px;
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
.summary-text {
  margin-left: 16px;
  font-size: 13px;
  color: var(--text-secondary);
}
.case-header {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
}
.case-title {
  font-size: 13px;
  color: var(--text-secondary);
}
.case-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin-bottom: 4px;
}
.case-groups {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px 20px;
  margin-bottom: 8px;
}
.case-group {
  min-width: 0;
}
.case-group-label {
  font-size: 12px;
  color: var(--accent);
  font-weight: 600;
  margin-bottom: 6px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--border-color);
}
.case-group-items {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.loading-cases {
  font-size: 13px;
  color: var(--text-secondary);
}
.profile-select-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
}
.profile-select-label {
  font-size: 13px;
  color: var(--text-secondary);
  white-space: nowrap;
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
.current-dts {
  margin-left: 12px;
  font-size: 13px;
  color: var(--text-secondary);
}
.tftp-panel { margin-top: 10px; padding: 10px 12px; border: 1px solid var(--border-color);
  border-radius: 6px; background: var(--bg-secondary); }
.tftp-head { display: flex; align-items: center; gap: 8px; font-weight: 600; margin-bottom: 8px; }
.tftp-row { display: flex; align-items: center; gap: 10px; font-size: 12px; padding: 4px 0; }
.tftp-station { min-width: 150px; font-weight: 600; }
.tftp-meta { min-width: 190px; text-align: right; color: var(--text-secondary); }
.flash-hint { color: var(--el-color-warning); margin-top: 2px; }
.auto-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
}
.auto-result-info {
  margin-top: 8px;
  line-height: 1.9;
  color: var(--text-secondary);
}
.auto-result-hint {
  margin-top: 12px;
  font-size: 14px;
  color: var(--text-primary);
}
</style>