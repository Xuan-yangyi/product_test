<template>
  <div class="production-view">
    <div class="page-header">
      <h2 class="page-title">生产测试</h2>
      <div class="header-actions">
        <el-tag size="small" type="info">u-boot 烧 OEM → TFTP 升级固件 → 串口验启动 → 接口测试</el-tag>
        <el-button size="small" @click="togglePrep">
          {{ prepOpen ? '收起工位准备' : '展开工位准备' }}
        </el-button>
        <el-button v-if="flow && flow.status === 'running'" type="danger" size="small" @click="abortFlow">
          中止
        </el-button>
      </div>
    </div>

    <div class="layout" :class="{ collapsed: !prepOpen }">
      <!-- 左：准备区 -->
      <el-card v-show="prepOpen" shadow="never" class="panel">
        <template #header>
          <div class="card-head">
            <span>工位准备</span>
            <el-button link size="small" @click="togglePrep">收起</el-button>
          </div>
        </template>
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
          <el-form-item label="工位号">
            <el-input v-model="form.station_no" placeholder="语音播报用，如 1；留空按 IP 末段" style="width: 200px" />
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
              {{ lineLabel }} 号池没有未使用的 SN：请先到「OEM 数据」导入，或到「IDH 工单」拉取
              <el-button size="small" text @click="$router.push('/oem')">去 OEM 数据</el-button>
              <el-button size="small" text @click="$router.push('/idh')">去 IDH 工单</el-button>
              <div v-if="otherLineHint" class="tip" style="margin-top: 4px">{{ otherLineHint }}</div>
            </div>
          </el-form-item>
          <el-form-item v-if="form.line !== 'SE13'" label="MAC">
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
              {{ lineLabel }} 号池没有未使用的 MAC：请先到「OEM 数据」导入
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
          <el-form-item label="TFTP Root">
            <el-input v-model="form.tftp_root"
              placeholder="留空=固件包目录，如 /data/product_test/data/Firmware/cv84x6/tftp" />
            <span class="tip">任务级 TFTP root（external=false 的内置 TFTP 生效）</span>
          </el-form-item>
          <el-form-item label="PRODUCT_TYPE">
            <el-input v-model="form.product_type" style="width: 120px" />
            <span class="tip">MODULE_TYPE</span>
            <el-input v-model="form.module_type" style="width: 150px" />
          </el-form-item>
          <el-form-item label="DTS_TYPE">
            <el-select v-model="form.dts_type" filterable allow-create
                       style="width: 240px" placeholder="按 DTS 自动判断产品线"
                       @change="onDtsChange">
              <el-option v-for="d in allDtsOptions" :key="d" :label="d" :value="d" />
            </el-select>
            <span class="tip">测试后恢复</span>
            <el-select v-model="form.restore_dts" filterable allow-create clearable
                       style="width: 220px" placeholder="选择正式 DTS（sm13v1 内存型号）">
              <el-option v-for="d in restoreDtsOptions" :key="d" :label="d" :value="d" />
            </el-select>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="starting" :disabled="flow?.status === 'running'"
                       @click="startFlow">开始生产流程</el-button>
            <el-button type="success" @click="openTaskCreate">新建循环任务</el-button>
            <el-button @click="loadAll">刷新</el-button>
          </el-form-item>
        </el-form>
        <div class="tip" style="margin-top: 6px">
          循环产测会自动按 id 取第一个 unused 的 SN/MAC，不需要在上方选择；每轮换板请断电后再上电。
        </div>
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
              <span>工位循环任务（{{ tasks.length }}/10）</span>
              <div>
                <el-button size="small" @click="loadTasks">刷新</el-button>
                <el-button type="success" size="small" @click="openTaskCreate">新建循环任务</el-button>
              </div>
            </div>
          </template>
          <el-table :data="tasks" size="small" height="260" empty-text="暂无循环任务">
            <el-table-column label="工位" min-width="150">
              <template #default="{ row }">
                <div>{{ row.name || row.station_ip }}</div>
                <div class="tip">{{ row.station_ip }}</div>
              </template>
            </el-table-column>
            <el-table-column label="工单/任务号" min-width="170">
              <template #default="{ row }">
                <template v-if="row.wo_no || row.idh_task_no">
                  <div>{{ row.wo_no || '-' }}</div>
                  <div class="tip">{{ row.idh_task_no || '' }}</div>
                </template>
                <span v-else class="tip">-</span>
              </template>
            </el-table-column>
            <el-table-column label="租约" width="110">
              <template #default="{ row }">
                <el-tag v-if="leaseOf(row.station_ip)" size="small"
                        :type="leaseOf(row.station_ip).kind === 'interface' ? 'warning' : 'success'">
                  {{ leaseLabel(leaseOf(row.station_ip)) }}
                </el-tag>
                <span v-else class="tip">无</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="100">              <template #default="{ row }">
                <el-tag size="small"
                        :type="row.last_result === 'fail' || row.status === 'failed' ? 'danger' : taskStatusType(row.status)"
                        :class="{ 'status-fail-blink': row.status === 'failed' }">
                  {{ row.last_result === 'fail' || row.status === 'failed' ? 'FAIL' : taskStatusText(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="轮次" width="70" prop="current_cycle" />
            <el-table-column label="当前 SN" min-width="160" prop="current_sn" show-overflow-tooltip />
            <el-table-column label="当前 MAC" min-width="150" prop="current_mac" show-overflow-tooltip />
            <el-table-column label="测试进度" min-width="190">
              <template #default="{ row }">
                <div>{{ (row.status === 'paused' ? row.message : (row.test_step || row.message)) || '-' }}</div>
                <div style="display: flex; gap: 6px; margin-top: 2px">
                  <el-tag type="success" size="small">PASS {{ row.test_passed || 0 }}</el-tag>
                  <el-tag type="danger" size="small">FAIL {{ row.test_failed || 0 }}</el-tag>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="当前步骤" min-width="180">
              <template #default="{ row }">
                <div>{{ stepLabel(row.current_step) }}</div>
                <el-progress v-if="row.tftp_total"
                             :percentage="tftpPercent(row)" :stroke-width="8"
                             :status="row.status === 'failed' ? 'exception' : undefined" />
                <div v-if="row.tftp_total" class="tftp-step-num">
                  {{ row.tftp_done || 0 }} / {{ row.tftp_total }} 个文件
                </div>
              </template>
            </el-table-column>
            <el-table-column label="成功/失败" width="90">
              <template #default="{ row }">{{ row.total_pass || 0 }} / {{ row.total_fail || 0 }}</template>
            </el-table-column>
            <el-table-column label="操作" width="290" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="openTaskDetail(row)">详情</el-button>
                <el-button v-if="row.status === 'running'" link type="warning"
                           @click="pauseTask(row)">暂停</el-button>
                <el-button v-if="['paused', 'pausing', 'failed'].includes(row.status)" link type="success"
                           @click="resumeTask(row)">恢复</el-button>
                <el-button v-if="row.status !== 'stopped'" link type="danger"
                           @click="cancelTask(row)">取消</el-button>
                <el-button v-if="row.status === 'failed' && row.oem_burned"
                           link type="danger" @click="markDefective(row)">不良品</el-button>
                <el-button v-if="['stopped', 'failed'].includes(row.status)"
                           link type="danger" @click="deleteTask(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>

          <div v-if="tftpOrders.length" class="tftp-panel">
            <div class="tftp-head">
              <span>TFTP 升级进度（按工单）</span>
              <el-tag size="small" type="warning">{{ tftpOrders.length }} 个工单升级中</el-tag>
            </div>
            <div v-for="(o, i) in tftpOrders" :key="o.wo_no || i" class="tftp-row">
              <span class="tftp-station" :title="o.station_names">{{ o.wo_no }}</span>
              <span class="tftp-ip" :title="o.station_names">{{ o.station_names }}</span>
              <el-progress :percentage="Math.min(100, o.percent || 0)" :stroke-width="10"
                           style="flex: 1; min-width: 140px" />
              <span class="tftp-meta">
                {{ o.files_done }}/{{ o.files_total }} 个文件 · {{ o.sent_mb }} MB · {{ o.speed_mibps }} MiB/s
              </span>
            </div>
          </div>
        </el-card>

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
          <div v-if="flow?.progress?.step" class="loop-line" style="margin-top: 8px">
            <span>测试进度：<b>{{ flow.progress.step }}</b></span>
            <span>PASS <b>{{ flow.progress.passed || 0 }}</b></span>
            <span>FAIL <b style="color: var(--el-color-danger)">{{ flow.progress.failed || 0 }}</b></span>
          </div>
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

    <el-dialog v-model="taskCreateVisible" title="新建工位循环任务" width="560px">
      <el-form :model="taskForm" label-width="120px" size="small">
        <el-form-item label="产品线">
          <el-select v-model="taskForm.line" style="width: 160px"
                     @change="onTaskLineChange">
            <el-option label="SM13" value="SM13" />
            <el-option label="SE13" value="SE13" />
          </el-select>
        </el-form-item>
        <el-form-item label="工位名称">
          <el-input v-model="taskForm.name" :placeholder="`例如 ${lineLabel}-工位-01`" />
        </el-form-item>
        <el-form-item label="工位设备 IP">
          <el-input v-model="taskForm.device_ip" placeholder="u-boot 会把它设为 ipaddr" />
        </el-form-item>
        <el-alert v-if="taskForm.device_ip && leaseOf(taskForm.device_ip)"
                  type="warning" :closable="false" show-icon style="margin: 0 0 12px 120px"
                  :title="`该工位已被${leaseLabel(leaseOf(taskForm.device_ip))}占用（${leaseOf(taskForm.device_ip).owner_id}）`" />
        <el-form-item label="工位号">
          <el-input v-model="taskForm.station_no" placeholder="如 1；留空按 IP 末段" />
        </el-form-item>
        <el-form-item label="固件">
          <el-select v-model="taskForm.firmware" style="width: 100%" placeholder="选择固件包">
            <el-option v-for="f in firmwareOptions" :key="f.name" :label="f.name" :value="f.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="TFTP Root">
          <el-input v-model="taskForm.tftp_root"
            placeholder="留空=固件包目录，如 /data/product_test/data/Firmware/cv84x6/tftp" />
          <span class="tip">按任务设置 TFTP root（external=false 的内置 TFTP 生效）</span>
        </el-form-item>
        <el-form-item label="Profile">
          <el-input v-model="taskForm.profile" placeholder="可选" />
        </el-form-item>
        <el-form-item label="DTS_TYPE">
          <el-select v-model="taskForm.dts_type" filterable allow-create style="width: 100%"
                     @change="onTaskDtsChange">
            <el-option v-for="d in allDtsOptions" :key="d" :label="d" :value="d" />
          </el-select>
        </el-form-item>
        <el-form-item label="恢复 DTS">
          <el-select v-model="taskForm.restore_dts" filterable allow-create clearable style="width: 100%">
            <el-option v-for="d in restoreDtsOptions" :key="d" :label="d" :value="d" />
          </el-select>
        </el-form-item>
        <el-form-item label="最大轮次">
          <el-input-number v-model="taskForm.max_cycles" :min="0" :max="100000" />
          <span class="tip">0 = 不限</span>
        </el-form-item>
        <el-form-item label="连续失败停机">
          <el-input-number v-model="taskForm.max_consecutive_failures" :min="1" :max="100" />
        </el-form-item>
        <el-form-item label="SSH 探测">
          <span class="tip">任务准备完成后 20 秒开始，每 5 秒连接一次</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="taskCreateVisible = false">取消</el-button>
        <el-button type="primary" :loading="taskCreating" @click="createTask">创建任务</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="taskDetailVisible" title="循环任务详情" width="92%" top="3vh"
               class="task-detail-dialog" :close-on-click-modal="false">
      <div v-if="taskDetail">
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="工位">{{ taskDetail.name || taskDetail.station_ip }}</el-descriptions-item>
          <el-descriptions-item label="IP">{{ taskDetail.station_ip }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag size="small"
                    :type="taskDetail.status === 'failed' ? 'danger' : taskDetail.status === 'running' ? 'warning' : 'info'"
                    :class="{ 'status-fail-blink': taskDetail.status === 'failed' }">
                {{ taskDetail.last_result === 'fail' || taskDetail.status === 'failed' ? 'FAIL' : taskStatusText(taskDetail.status) }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="轮次">{{ taskDetail.current_cycle || 0 }}</el-descriptions-item>
          <el-descriptions-item label="当前 SN">{{ taskDetail.current_sn || '-' }}</el-descriptions-item>
          <el-descriptions-item label="当前 MAC">{{ taskDetail.current_mac || '-' }}</el-descriptions-item>
          <el-descriptions-item label="当前步骤">
            <div>{{ stepLabel(taskDetail.current_step) }}</div>
            <el-progress v-if="taskDetail.tftp_total"
                         :percentage="tftpPercent(taskDetail)" :stroke-width="8"
                         :status="taskDetail.status === 'failed' ? 'exception' : undefined" />
            <div v-if="taskDetail.tftp_total" class="tftp-step-num">
              {{ taskDetail.tftp_done || 0 }} / {{ taskDetail.tftp_total }} 个文件
            </div>
          </el-descriptions-item>
          <el-descriptions-item label="测试进度">{{ testCurrentStep || taskDetail.test_step || '-' }}</el-descriptions-item>
          <el-descriptions-item label="用例 PASS/FAIL">{{ taskDetail.test_passed || 0 }} / {{ taskDetail.test_failed || 0 }}</el-descriptions-item>
          <el-descriptions-item label="最近结果">
            <el-tag v-if="taskDetail.last_result" size="small"
                    :type="taskDetail.last_result === 'pass' ? 'success' : 'danger'">
              {{ taskDetail.last_result }}
            </el-tag>
            <span v-else>-</span>
          </el-descriptions-item>
          <el-descriptions-item label="成功/失败">{{ taskDetail.total_pass || 0 }} / {{ taskDetail.total_fail || 0 }}</el-descriptions-item>
          <el-descriptions-item label="连续失败">{{ taskDetail.consecutive_failures || 0 }}</el-descriptions-item>
          <el-descriptions-item label="工单号">{{ taskDetail.wo_no || '-' }}</el-descriptions-item>
          <el-descriptions-item label="产测码">{{ taskDetail.test_code || '-' }}</el-descriptions-item>
          <el-descriptions-item label="IDH 任务号">{{ taskDetail.idh_task_no || '-' }}</el-descriptions-item>
          <el-descriptions-item label="消息" :span="3">{{ taskDetail.message || '-' }}</el-descriptions-item>
          <el-descriptions-item label="错误" :span="3">
            <div style="color: var(--el-color-danger); white-space: pre-line; max-height: 160px; overflow-y: auto">
              {{ taskDetail.last_error || '-' }}
            </div>
          </el-descriptions-item>
        </el-descriptions>
        <!-- 本工位 TFTP 升级进展（多工位同时刷机时各自一行，任务表下方另有总览） -->
        <template v-if="taskTftp || taskDetail.tftp_total">
          <div style="margin: 12px 0 6px"><b>TFTP 升级进展</b></div>
          <div class="tftp-row">
            <span class="tftp-station">{{ taskDetail.name || taskDetail.station_ip }}</span>
            <el-progress :percentage="Math.min(100, Number(taskTftp?.percent ?? tftpPercent(taskDetail)))"
                         :stroke-width="10" style="flex: 1; min-width: 160px" />
            <span class="tftp-meta">
              {{ taskTftp?.files_done ?? (taskDetail.tftp_done || 0) }}/{{ taskTftp?.files_total ?? (taskDetail.tftp_total || 0) }} 个文件
              <template v-if="taskTftp"> · {{ taskTftp.sent_mb }} MB · {{ taskTftp.speed_mibps }} MiB/s</template>
            </span>
          </div>
        </template>

        <div style="margin: 12px 0 6px"><b>测试用例</b>
          <span class="tip" style="margin-left: 8px">进行中/等待中的用例会实时刷新</span>
        </div>
        <div class="test-summary">
          <el-tag type="success" size="small">PASS {{ testPassed }}</el-tag>
          <el-tag type="danger" size="small">FAIL {{ testFailed }}</el-tag>
          <el-tag type="info" size="small">SKIP {{ testSkipped }}</el-tag>
          <span class="tip">共 {{ testSteps.length }} 项</span>
        </div>
        <div v-if="testProgressInfo?.upload_test_files" class="hint" style="margin-bottom: 6px">
          上传测试文件：{{ testProgressInfo.upload_test_files.percent || 0 }}%
          （{{ uploadPhaseText(testProgressInfo.upload_test_files) }}）
        </div>
        <el-progress v-if="testProgressInfo?.upload_test_files"
                     :percentage="Math.min(100, Number(testProgressInfo.upload_test_files.percent || 0))"
                     :stroke-width="8" style="margin-bottom: 6px" />
        <el-table :data="testSteps" size="small" height="300" row-key="step_index"
                  empty-text="暂无测试用例结果" :row-class-name="testRowClass">
          <el-table-column type="index" label="#" width="50" />
          <el-table-column label="用例" min-width="170">
            <template #default="{ row }">{{ caseLabel(row) }}</template>
          </el-table-column>
          <el-table-column prop="step_name" label="内部名" min-width="190" show-overflow-tooltip />
          <el-table-column label="结果" width="90">
            <template #default="{ row }">
              <el-tag size="small"
                      :type="row.result === 'pass' ? 'success'
                             : row.result === 'fail' ? 'danger'
                             : row.result === 'running' ? 'warning' : 'info'">
                {{ row.result === 'running' ? '进行中'
                   : row.result === 'pending' ? '等待'
                   : String(row.result || '').toUpperCase() }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="耗时" width="90">
            <template #default="{ row }">{{ row.result === 'running' ? '…' : (row.duration_ms || 0) + 'ms' }}</template>
          </el-table-column>
          <el-table-column prop="message" label="详情" min-width="320" show-overflow-tooltip />
        </el-table>

        <div style="margin: 12px 0 6px"><b>已完成设备（{{ taskRuns.length }}）</b></div>
        <el-table :data="taskRuns" size="small" height="380" row-key="id" empty-text="暂无完成记录">
          <el-table-column prop="cycle" label="轮次" width="70" />
          <el-table-column prop="sn0" label="SN0" min-width="160" />
          <el-table-column prop="sn1" label="SN1" min-width="160" />
          <el-table-column prop="mac0" label="MAC0" min-width="140" />
          <el-table-column prop="mac1" label="MAC1" min-width="140" />
          <el-table-column label="结果" width="80">
            <template #default="{ row }">
              <el-tag size="small" :type="row.result === 'pass' ? 'success' : 'danger'">{{ row.result }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="finished_at" label="时间" width="160" />
          <el-table-column prop="error" label="错误" min-width="160" show-overflow-tooltip />
        </el-table>
        <div style="margin: 12px 0 6px"><b>日志</b>
          <span class="tip" style="margin-left: 8px">下方为任务日志，接口测试实时日志在其后</span>
        </div>
        <pre class="log" style="max-height: 240px">{{ (taskDetail.logs || []).join('\n') || '暂无日志' }}</pre>
        <template v-if="taskTestLogs.length">
          <div style="margin: 12px 0 6px"><b>接口测试实时日志（{{ taskTestLogs.length }}）</b></div>
          <LogViewer :logs="taskTestLogs" />
        </template>
      </div>
      <template #footer>
        <el-button v-if="taskDetail && taskDetail.status === 'running'"
                   type="warning" @click="pauseTask(taskDetail)">暂停</el-button>
        <el-button v-if="taskDetail && (taskDetail.status === 'paused' || taskDetail.status === 'pausing')"
                   type="success" @click="resumeTask(taskDetail)">恢复</el-button>
        <el-button v-if="taskDetail && !['stopped', 'failed'].includes(taskDetail.status)"
                   type="danger" @click="cancelTask(taskDetail)">取消任务</el-button>
        <el-button v-if="taskDetail && ['stopped', 'failed'].includes(taskDetail.status)"
                   type="danger" @click="deleteTask(taskDetail)">删除任务</el-button>
        <el-button @click="taskDetailVisible = false">关闭</el-button>
      </template>
    </el-dialog>
    <InteractDialog :request="currentInteraction" @response="onTaskInteraction" />
  </div>
</template>

<script setup lang="ts">
defineOptions({ name: 'ProductionTestView' })
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import http from '@/api/http'
import OemBurnDialog from '@/components/OemBurnDialog.vue'
import TestProgress from '@/components/TestProgress.vue'
import LogViewer from '@/components/LogViewer.vue'
import InteractDialog from '@/components/InteractDialog.vue'
import { useProductLine } from '@/stores/productLine'

const router = useRouter()
const productLine = useProductLine()

const cfg = ref<any>(null)
const firmwareOptions = ref<any[]>([])
const snOptions = ref<any[]>([])
const macOptions = ref<any[]>([])
const otherLineHint = ref('')
const restoreDtsOptions = ref<string[]>([])
const allDtsOptions = ref<string[]>([])
const dtsGroups = ref<Record<string, string[]>>({})
const DTS_LINE_GROUPS: Record<string, string[]> = { SE13: ['se13v1'], SM13: ['sm13v1', 'sm13v2'] }
const profileOptions = ref<string[]>([])
const oemPickVisible = ref(false)
const pickedSn = ref<any>(null)
const pickedMac = ref<any>(null)
const flow = ref<any>(null)
const testInfo = ref<any>(null)
// 工位准备面板可折叠，折叠状态在浏览器本地记住
const prepOpen = ref(localStorage.getItem('prodPrepOpen') !== '0')
function togglePrep() {
  prepOpen.value = !prepOpen.value
  localStorage.setItem('prodPrepOpen', prepOpen.value ? '1' : '0')
}
const starting = ref(false)
let pollTimer: number | undefined
let lastFlowStatus = ''   // 用于只在流程状态「刚刚变化」时弹一次结束弹窗

// 流程结束弹窗
const STAGE_LABEL: Record<string, string> = {
  prepare: '准备（选号/校验固件）',
  preparing: '准备（固件/OEM）',
  uboot: 'u-boot 烧录 OEM / TFTP 刷机',
  upgrading: 'TFTP 升级固件',
  waiting_flash: '等待重启刷机（请重启板子）',
  booting: '启动检测（等 login）',
  testing: '接口测试',
  restore_dts: '恢复正式 DTS',
  waiting_power_off: '等待上电',
  idle: '空闲',
  done: '完成',
  failed: '失败',
  paused: '已暂停',
  stopped: '已停止',
}
function stepLabel(s: string) {
  return STAGE_LABEL[s] || s || '-'
}
function tftpPercent(row: any) {
  const total = Number(row?.tftp_total || 0)
  const done = Number(row?.tftp_done || 0)
  return total ? Math.min(100, Math.round(done * 1000 / total) / 10) : 0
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

const tasks = ref<any[]>([])
const leases = ref<any[]>([])
const tftpOrders = ref<any[]>([])
// 按工位的 TFTP 升级进展（多工位同时刷机时逐个显示）
const tftpStations = ref<any[]>([])
let tftpLastGood = 0
const taskCreateVisible = ref(false)
const taskCreating = ref(false)
const taskDetailVisible = ref(false)
const taskDetail = ref<any>(null)
const taskRuns = ref<any[]>([])
const testSteps = ref<any[]>([])
const testStepsTestId = ref('')
const testStepsCycle = ref(-1)
// 当前接口测试的实时步骤/进度/日志（任务详情里展示每个测试项进展）
const testCurrentStep = ref('')
const testProgressInfo = ref<any>({})
const taskTestLogs = ref<any[]>([])
let taskLogSeq = 0
let taskLogTestId = ''
let taskTimer: number | undefined
const currentInteraction = ref<any>(null)
let interactionTimer: number | undefined
const taskForm = reactive<any>({
  line: 'SM13',
  name: '', device_ip: '', firmware: '', tftp_root: '', station_no: '', profile: '',
  dts_type: '', restore_dts: '', product_type: '', module_type: '',
  product: 'SM13', chip: 'CV84X6', hw_version: 'V1.0', test_type: '',
  max_cycles: 0, max_consecutive_failures: 3, wait_down_timeout: 600,
})

const LINE_DEFAULTS: Record<string, any> = {
  // SM13：产测直接使用设备正式 dts；
  // 刷机后系统 eth1 固定 192.168.150.1（u-boot 与 Linux 共用这个地址）
  SM13: { test_type: 'sm13_interface_test', product_type: '0x16', module_type: 'S64-N3-83-10',
          dts_type: 'cv84x6_sm13v1_32G', restore_dts: 'cv84x6_sm13v1_32G',
          product: 'SM13', chip: 'CV84X6', device_ip: '192.168.150.1', uboot_ip: '192.168.150.1' },
  SE13: { test_type: 'se13_interface_test', product_type: '0x01', module_type: 'S64-A0-A3-10',
          dts_type: 'cv84x6_se13v1_32G', restore_dts: '',
          product: 'SE13', chip: 'CV84X6', device_ip: '' },
}

const form = reactive<any>({
  line: 'SM13', test_type: '', product_type: '', module_type: '', dts_type: '', restore_dts: '',
  product: '', chip: 'BM1688', hw_version: 'V1.0',
  sn_id: null, mac_id: null, device_ip: '', uboot_ip: '', firmware: '', profile: '',
  tftp_root: '', station_no: '',
})

// 页面随当前产品线初始化：X2 = SE13，其余默认 SM13（/production 现在对两条线都开放）
const lineLabel = computed(() => (form.line === 'SE13' ? 'SE13' : 'SM13'))
const initialLine = (): 'SM13' | 'SE13' =>
  (productLine.current.value === 'X2' ? 'SE13' : 'SM13')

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

// 单次/循环生产：按选择的 DTS_TYPE 判断产品线（SE13/SM13），并切换号池/默认模板
function lineFromDts(dts: string): 'SE13' | 'SM13' | '' {
  const t = String(dts || '').toLowerCase()
  if (t.includes('se13')) return 'SE13'
  if (t.includes('sm13')) return 'SM13'
  return ''
}

function onDtsChange(dts: string) {
  const line = lineFromDts(dts)
  if (!line || line === form.line) return
  const keepDts = form.dts_type
  Object.assign(form, LINE_DEFAULTS[line] || {})
  form.dts_type = keepDts
  form.sn_id = null
  form.mac_id = null
  pickedSn.value = null
  pickedMac.value = null
  loadPool()
  ElMessage.info(`已按 DTS 切换到 ${line} 产品线`)
}

function onTaskDtsChange(dts: string) {
  const line = lineFromDts(dts)
  if (!line || line === taskForm.line) return
  const keepDts = taskForm.dts_type
  onTaskLineChange(line)
  taskForm.line = line
  taskForm.dts_type = keepDts
}

function onLineChange(line: string) {
  Object.assign(form, LINE_DEFAULTS[line] || {})
  // 换产品线必须清掉已选号，否则会拿别的线的号去跑
  form.sn_id = null
  form.mac_id = null
  pickedSn.value = null
  pickedMac.value = null
  // 模板随产品线走：SE13 选 SE13 模板，SM13 选 SM13 模板
  const match = profileOptions.value.find((n: string) => n.includes(line))
  if (match) form.profile = match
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
    // SE13/SM13 模板都列出来（任务弹窗可切产品线），默认选当前产品线对应的模板
    profileOptions.value = (pr?.profiles || []).map((p: any) => p.name)
      .filter((n: string) => n.includes('SM13') || n.includes('SE13'))
    if (!form.profile) {
      form.profile = profileOptions.value.find((n: string) => n.includes(lineLabel.value))
        || profileOptions.value[0] || ''
    }
  } catch (e: any) { /* 忽略 */ }
  try {
    // 恢复 DTS 的可选项：sm13v1 是正式设备 dts（16/24/32/64G）
    const rules: any = await http.get('/oem/rules', { silent: true } as any)
    const groups = rules?.dts_groups || {}
    dtsGroups.value = groups
    allDtsOptions.value = [
      ...(groups.se13v1 || []), ...(groups.sm13v1 || []),
      ...(groups.sm13v2 || []),
    ]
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
        otherLineHint.value = `其他产品线还有未使用号：${parts.join('，')}。号池按产品线隔离，需在 OEM 数据页把产品线切到 ${form.line} 后重新导入`
      }
    } catch { /* 忽略 */ }
  }
}

async function startFlow() {
  if (!form.device_ip) { ElMessage.warning('请填写工位设备 IP'); return }
  // 按 DTS_TYPE 兜底推导产品线（用户手工输入 DTS 未触发 change 时）
  const dtsLine = lineFromDts(form.dts_type)
  if (dtsLine && dtsLine !== form.line) {
    const keepDts = form.dts_type
    Object.assign(form, LINE_DEFAULTS[dtsLine] || {})
    form.dts_type = keepDts
    form.sn_id = null
    form.mac_id = null
    pickedSn.value = null
    pickedMac.value = null
    await loadPool()
  }
  const needMac = form.line !== 'SE13'
  if (!form.sn_id || (needMac && !form.mac_id)) {
    ElMessage.warning(needMac ? '请选择 SN 与 MAC' : '请选择 Device SN')
    return
  }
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

function taskStatusType(s: string) {
  return s === 'running' || s === 'waiting_sn' ? 'warning'
    : s === 'paused' || s === 'pausing' ? 'info'
    : s === 'failed' ? 'danger' : 'success'
}

function taskStatusText(s: string) {
  return s === 'waiting_sn' ? '等待补号' : s
}

const testPassed = computed(() => testSteps.value.filter((s: any) => s.result === 'pass').length)
const testFailed = computed(() => testSteps.value.filter((s: any) => s.result === 'fail').length)
const testSkipped = computed(() => testSteps.value.filter((s: any) => s.result === 'skip').length)

function testRowClass({ row }: any) {
  return row.result === 'fail' ? 'case-fail' : row.result === 'pass' ? 'case-pass'
    : row.result === 'running' ? 'case-running' : 'case-skip'
}

function uploadPhaseText(p: any) {
  const map: Record<string, string> = {
    prepare: '创建设备目录', pack: '打包', transfer: '传输',
    extract: '解压', verify: 'MD5 校验', done: '完成', error: '失败',
  }
  const phase = map[String(p?.phase || '')] || p?.phase || ''
  return p?.detail ? `${phase}：${p.detail}` : phase
}

// 轮询时只替换真正变化的行，未变化的行保持原对象，避免表格整体重绘闪烁
function mergeRows(oldRows: any[], newRows: any[], key: string) {
  const oldMap = new Map(oldRows.map((r: any) => [String(r[key]), r]))
  let changed = oldRows.length !== newRows.length
  const merged = newRows.map((r: any) => {
    const old = oldMap.get(String(r[key]))
    if (old && JSON.stringify(old) === JSON.stringify(r)) return old
    changed = true
    return r
  })
  return changed ? merged : oldRows
}

function caseLabel(row: any) {
  let s = row.step_label || row.step_name || ''
  // 历史结果库把 message 存进了 step_label（如“步骤 USB检测 失败”），这里还原成用例名
  if (s.startsWith('步骤 ')) s = s.slice(3)
  s = s.replace(/[ ]*(通过|失败)$/, '')
  return s || row.step_name || '-'
}

function openTaskCreate() {
  const line = form.line || 'SM13'
  const defs = LINE_DEFAULTS[line] || LINE_DEFAULTS.SM13
  Object.assign(taskForm, {
    line,
    name: form.device_ip ? `工位 ${form.device_ip}` : '',
    device_ip: form.device_ip,
    firmware: form.firmware,
    tftp_root: form.tftp_root,
    station_no: form.station_no || (form.device_ip ? form.device_ip.split('.').pop() : ''),
    profile: form.profile,
    dts_type: form.dts_type || defs.dts_type,
    restore_dts: form.restore_dts || defs.restore_dts,
    product_type: form.product_type || defs.product_type,
    module_type: form.module_type || defs.module_type,
    product: form.product || defs.product,
    chip: form.chip || defs.chip,
    hw_version: form.hw_version || 'V1.0',
    test_type: form.test_type || defs.test_type,
    max_cycles: 0,
    max_consecutive_failures: 3,
    wait_down_timeout: 600,
  })
  taskCreateVisible.value = true
}

function onTaskLineChange(line: string) {
  const defs = LINE_DEFAULTS[line] || {}
  // 只覆盖产品相关字段，保留已填的工位 IP/固件/TFTP 等
  taskForm.test_type = defs.test_type || ''
  taskForm.product_type = defs.product_type || ''
  taskForm.module_type = defs.module_type || ''
  taskForm.dts_type = defs.dts_type || ''
  taskForm.restore_dts = defs.restore_dts || ''
  taskForm.product = defs.product || ''
  taskForm.chip = defs.chip || 'CV84X6'
}

async function createTask() {
  if (!taskForm.device_ip) { ElMessage.warning('请填写工位设备 IP'); return }
  if (!taskForm.firmware) { ElMessage.warning('请选择固件'); return }
  const dtsLine = lineFromDts(taskForm.dts_type)
  if (dtsLine && dtsLine !== taskForm.line) {
    const keepDts = taskForm.dts_type
    onTaskLineChange(dtsLine)
    taskForm.line = dtsLine
    taskForm.dts_type = keepDts
  }
  taskCreating.value = true
  try {
    await http.post('/production/loop/tasks', { ...taskForm, server_ip: '' },
      { timeout: 30000 } as any)
    ElMessage.success('循环任务已创建')
    taskCreateVisible.value = false
    await loadTasks()
    startTaskPolling()
  } catch (e: any) {
    ElMessage.error(e?.message || '创建任务失败')
  } finally {
    taskCreating.value = false
  }
}

async function loadTasks() {
  try {
    const res: any = await http.get('/production/loop/tasks', { silent: true } as any)
    tasks.value = res?.items || []
    if (taskDetailVisible.value && taskDetail.value?.id) {
      await refreshTaskDetail()
    }
  } catch { /* 忽略 */ }
  loadLeases()
}

async function loadLeases() {
  try {
    const res: any = await http.get('/production/stations/leases', { silent: true } as any)
    leases.value = res?.leases || []
  } catch { /* 忽略 */ }
}

function leaseOf(ip: string) {
  return leases.value.find((l: any) => l.resource === `station:${ip}`)
}

function leaseLabel(l: any) {
  if (!l) return ''
  if (l.kind === 'shared') {
    const n = Object.keys((l.meta && l.meta.owners) || {}).length
    return `TFTP共享(${n})`
  }
  return l.kind === 'interface' ? '接口循环' : l.kind === 'production' ? '生产循环' : (l.kind || '占用')
}

function hasActiveTftpStage() {
  return tasks.value.some((t: any) => {
    if (['failed', 'stopped'].includes(t.status)) return false
    const done = Number(t.tftp_done || 0)
    const total = Number(t.tftp_total || 0)
    return (total > 0 && done < total) ||
      ['preparing', 'uboot', 'upgrading'].includes(t.current_step)
  })
}

async function loadTftp() {
  try {
    const res: any = await http.get('/production/tftp/status', { silent: true } as any)
    const items = res?.orders || []
    const stations = res?.stations || []
    if (stations.length) tftpStations.value = stations
    else if (!hasActiveTftpStage() && Date.now() - tftpLastGood > 15000) tftpStations.value = []
    if (items.length) {
      tftpOrders.value = items
      tftpLastGood = Date.now()
    } else if (!hasActiveTftpStage() && Date.now() - tftpLastGood > 15000) {
      // 文件之间/接口短暂异常时保留上一帧，避免进度条一闪一闪
      tftpOrders.value = []
    }
  } catch {
    if (!hasActiveTftpStage() && Date.now() - tftpLastGood > 15000) {
      tftpOrders.value = []
      tftpStations.value = []
    }
  }
}

async function refreshTaskDetail() {
  if (!taskDetail.value?.id) return
  try {
    const detail: any = await http.get(`/production/loop/tasks/${taskDetail.value.id}`,
      { silent: true } as any)
    const prev = taskDetail.value || {}
    if (JSON.stringify(prev) !== JSON.stringify(detail)) {
      taskDetail.value = detail
    }
    // 进入新一轮/任务继续时，清空上一轮用例结果
    const cyc = Number(detail.current_cycle || 0)
    if (cyc !== testStepsCycle.value) {
      testStepsCycle.value = cyc
      testSteps.value = []
      testStepsTestId.value = ''
    }
    const r: any = await http.get(`/production/loop/tasks/${detail.id}/runs?page=1&page_size=500`,
      { silent: true } as any)
    taskRuns.value = mergeRows(taskRuns.value, r?.items || [], 'id')
    // 用例明细：只取当前 cycle、且属于本次任务 session 的记录；
    // 不能回退到上一轮/上一次任务的 test_id，否则会显示旧用例结果。
    const curCycle = String(detail.current_cycle || 0)
    const sessionStart = detail.started_at || ''
    let tid = ''
    for (const run of taskRuns.value) {
      if (!run.test_id) continue
      if (String(run.cycle ?? '') !== curCycle) continue
      if (sessionStart && run.started_at && run.started_at < sessionStart) continue
      tid = run.test_id
      break
    }
    if (!tid && detail.current_flow_id) {
      try {
        const f: any = await http.get(`/production/flow/${detail.current_flow_id}`,
          { silent: true } as any)
        tid = f?.test_id || ''
      } catch { /* ignore */ }
    }
    // 切换 test_id 时才清空；普通轮询不清空、不整体重绘
    if (tid && tid !== testStepsTestId.value) {
      testStepsTestId.value = tid
      testSteps.value = []
    }
    if (tid) {
      let steps: any[] = []
      try {
        const t: any = await http.get(`/tests/${tid}`, { silent: true } as any)
        // 运行中优先用 all_steps（已完 + 进行中 + 待执行），否则看不到当前项
        steps = (t?.all_steps && t.all_steps.length) ? t.all_steps : (t?.steps || [])
        testCurrentStep.value = t?.current_step_label || t?.current_step_name || ''
        testProgressInfo.value = t?.progress || {}
      } catch { /* 运行中的测试可能已丢失，回退到历史结果库 */ }
      if (!steps.length) {
        try {
          const h: any = await http.get(`/results/${tid}`, { silent: true } as any)
          steps = h?.steps || []
        } catch { /* ignore */ }
      }
      steps = steps.slice().sort((a: any, b: any) => (a.step_index ?? 0) - (b.step_index ?? 0))
      testSteps.value = mergeRows(testSteps.value, steps, 'step_index')
      await fetchTaskTestLogs(tid)
    }
  } catch { /* 忽略 */ }
}

async function openTaskDetail(row: any) {
  taskDetail.value = row
  taskRuns.value = []
  testSteps.value = []
  testStepsTestId.value = ''
  testStepsCycle.value = -1
  testCurrentStep.value = ''
  testProgressInfo.value = {}
  taskTestLogs.value = []
  taskLogSeq = 0
  taskLogTestId = ''
  taskDetailVisible.value = true
  await refreshTaskDetail()
}

// 任务详情里的接口测试实时日志：按 seq 增量拉取，避免只看到任务级少量日志
async function fetchTaskTestLogs(testId: string) {
  if (!testId) return
  if (testId !== taskLogTestId) {
    taskLogTestId = testId
    taskLogSeq = 0
    taskTestLogs.value = []
  }
  try {
    const res: any = await http.get(`/tests/${testId}/logs`,
      { params: { after_seq: taskLogSeq, limit: 200 }, silent: true } as any)
    const entries = res?.logs || []
    if (!entries.length) return
    const next = taskTestLogs.value.slice()
    const keys = new Set(next.map((x: any) => `${x.timestamp}|${x.source}|${x.message}`))
    for (const e of entries) {
      const seq = Number(e.seq || 0)
      if (seq > taskLogSeq) taskLogSeq = seq
      const key = `${e.timestamp}|${e.source}|${e.message}`
      if (keys.has(key)) continue
      keys.add(key)
      next.push({ timestamp: e.timestamp || '', level: e.level || 'INFO',
                  source: e.source || '', message: e.message || '' })
    }
    taskTestLogs.value = next.slice(-800)
  } catch { /* 测试对象被清理时保留已有日志 */ }
}

// 任务详情里显示本工位的 TFTP 进展（多工位时只看自身，多工位总览在任务表下方）
const taskTftp = computed(() => {
  const ip = String(taskDetail.value?.station_ip || '')
  if (!ip) return null
  const rows = tftpStations.value.filter((o: any) => o.peer_ip === ip)
  if (!rows.length) return null
  return rows[0]
})

async function pauseTask(row: any) {
  try {
    await http.post(`/production/loop/tasks/${row.id}/pause`, {})
    ElMessage.info('已请求暂停（当前设备完成后暂停）')
    await loadTasks()
  } catch (e: any) { ElMessage.error(e?.message || '暂停失败') }
}

async function resumeTask(row: any) {
  try {
    await http.post(`/production/loop/tasks/${row.id}/resume`, {})
    testSteps.value = []
    testStepsTestId.value = ''
    testStepsCycle.value = -1
    ElMessage.success('任务已恢复，测试用例已重置')
    await loadTasks()
  } catch (e: any) { ElMessage.error(e?.message || '恢复失败') }
}

async function cancelTask(row: any) {
  try {
    await ElMessageBox.confirm(
      `确定取消工位「${row.name || row.station_ip}」的任务？取消后任务会从列表移除，需要重新创建。`,
      '取消任务',
      { type: 'warning', confirmButtonText: '确认取消', cancelButtonText: '再想想' },
    )
  } catch {
    return
  }
  try {
    await http.post(`/production/loop/tasks/${row.id}/cancel`, {})
    if (taskDetailVisible.value && taskDetail.value?.id === row.id) {
      taskDetailVisible.value = false
    }
    ElMessage.info('任务已取消并从列表移除')
    await loadTasks()
  } catch (e: any) { ElMessage.error(e?.message || '取消失败') }
}

async function markDefective(row: any) {
  try {
    await ElMessageBox.confirm(
      `将工位「${row.name || row.station_ip}」的当前产品标记为不良品？\n` +
      '当前 SN/MAC 会标记为 defective 不再分配，随后使用下一组 SN/MAC 创建新任务。',
      '确认不良品',
      { type: 'warning', confirmButtonText: '标记不良品', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    const r: any = await http.post(`/production/loop/tasks/${row.id}/failure-action`,
      { action: 'defective' })
    ElMessage.success(`已标记不良品，新任务 SN=${r?.current_sn || '待领取'}`)
    await loadTasks()
  } catch (e: any) { ElMessage.error(e?.message || '标记失败') }
}

async function deleteTask(row: any) {
  try {
    await ElMessageBox.confirm(
      `删除工位「${row.name || row.station_ip}」的任务？\n` +
      '任务配置、轮次记录会被清空；已经写入 OEM 的 SN/MAC 保持占用、不能再复用；OEM 检查失败或未写 OEM 的会释放回号池。',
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
    await http.delete(`/production/loop/tasks/${row.id}`)
    if (taskDetailVisible.value && taskDetail.value?.id === row.id) {
      taskDetailVisible.value = false
    }
    ElMessage.success('任务已删除，SN/MAC 已释放回号池')
    await loadTasks()
  } catch (e: any) { ElMessage.error(e?.message || '删除失败') }
}

function startTaskPolling() {
  stopTaskPolling()
  taskTimer = window.setInterval(() => { loadTasks(); loadTftp() }, 3000)
}

function stopTaskPolling() {
  if (taskTimer) { window.clearInterval(taskTimer); taskTimer = undefined }
}

async function pollTaskInteractions() {
  if (currentInteraction.value) return
  try {
    const res: any = await http.get('/tests/interactions/pending', { silent: true } as any)
    for (const it of (res?.interactions || [])) {
      const task = tasks.value.find((t: any) =>
        t.current_test_id && t.current_test_id === it.test_id)
      if (task) {
        const label = task.name || task.station_ip
        currentInteraction.value = {
          ...it,
          message: `工位 ${label}（${task.station_ip}）：${it.message}`,
        }
        break
      }
    }
  } catch { /* 忽略 */ }
}

async function onTaskInteraction(action: string, value?: string) {
  const req = currentInteraction.value
  currentInteraction.value = null
  if (!req) return
  try {
    await http.post(`/tests/${req.test_id}/interact`, { action, value })
  } catch (e: any) {
    ElMessage.error(e?.message || '人工确认提交失败')
  }
  setTimeout(pollTaskInteractions, 500)
}

function startInteractionPolling() {
  stopInteractionPolling()
  interactionTimer = window.setInterval(pollTaskInteractions, 2000)
}

function stopInteractionPolling() {
  if (interactionTimer) {
    window.clearInterval(interactionTimer)
    interactionTimer = undefined
  }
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
  // /production 现在对 SM13/SE13 都开放：按当前产品线初始化表单（X2 = SE13）
  const line = initialLine()
  if (form.line !== line) {
    form.line = line
    taskForm.line = line
    onTaskLineChange(line)
  }
  Object.assign(form, LINE_DEFAULTS[form.line] || LINE_DEFAULTS.SM13)
  loadAll()
  loadTasks().then(() => startTaskPolling())
  loadTftp()
  startInteractionPolling()
})

onBeforeUnmount(() => {
  stopPolling()
  stopTaskPolling()
  stopInteractionPolling()
})
</script>

<style scoped>
.production-view { padding: 16px; }
.page-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.page-title { margin: 0; font-size: 18px; }
.header-actions { display: flex; align-items: center; gap: 8px; }
.layout { display: grid; grid-template-columns: 420px 1fr; gap: 12px; align-items: start; }
.layout.collapsed { grid-template-columns: 1fr; }
.layout.collapsed .right-col { grid-column: 1; }
.right-col { display: flex; flex-direction: column; gap: 12px; }
.card-head { display: flex; align-items: center; justify-content: space-between; }
.tip { color: var(--text-secondary); font-size: 12px; margin-left: 6px; }
.opt-main { line-height: 1.5; }
.loop-line { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; font-size: 13px; margin-bottom: 6px; }
.loop-log { margin-top: 8px; max-height: 150px; overflow: auto; font-size: 12px;
  color: var(--text-secondary); background: rgba(0,0,0,0.12); padding: 6px 8px; border-radius: 4px; }
.test-summary { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.status-fail-blink { font-weight: 700; animation: statusFailBlink 1s infinite; }
.tftp-panel { margin-top: 10px; padding: 10px 12px; border: 1px solid var(--border-color); border-radius: 6px; background: var(--bg-secondary); }
.tftp-head { display: flex; align-items: center; gap: 8px; font-weight: 600; margin-bottom: 8px; }
.tftp-row { display: flex; align-items: center; gap: 10px; font-size: 12px; padding: 4px 0; }
.tftp-station { min-width: 170px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tftp-ip { min-width: 140px; max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-secondary); }
.tftp-meta { min-width: 190px; text-align: right; color: var(--text-secondary); }
.tftp-step-num { font-size: 11px; color: var(--text-secondary); }
@keyframes statusFailBlink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.2; }
}
:deep(.case-fail) { color: var(--el-color-danger); }
:deep(.case-pass) { color: var(--el-color-success); }
:deep(.case-skip) { color: var(--el-color-info); }
:deep(.case-running) { color: var(--el-color-warning); font-weight: 600; }
pre.log {
  max-height: 320px;
  overflow-y: auto;
  overflow-x: auto;
  white-space: pre-wrap;
  word-break: break-all;
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  background: var(--bg-secondary);
  padding: 10px;
  border-radius: 4px;
}
:deep(.task-detail-dialog .el-dialog__body) {
  max-height: 70vh;
  overflow-y: auto;
}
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
