<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, fmt, fmtArea, PANEL_STATUS, WALL_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'
import WallCanvas from '../components/WallCanvas.vue'
import PanelDrawer from '../components/PanelDrawer.vue'

const auth = useAuth()
const toast = useToast()
const route = useRoute()
const wallId = route.params.id

const wall = ref(null)
const loading = ref(true)
const err = ref('')
const drawerPanel = ref(null)
const issueCode = ref('')
const installCode = ref('')
const cutForms = reactive({})
const busy = ref(false)

const role = computed(() => auth.role)

async function load() {
  loading.value = true
  err.value = ''
  try {
    wall.value = await api(`/walls/${wallId}`)
    for (const p of wall.value.panels) {
      if (!cutForms[p.id]) cutForms[p.id] = { w: p.w, h: p.h }
    }
  } catch (e) {
    err.value = e.message
  } finally {
    loading.value = false
  }
}

const statusByCol = computed(() => {
  const m = {}
  for (const p of wall.value?.panels || []) m[p.col_index] = p.status
  return m
})

const canvasPanels = computed(() =>
  (wall.value?.panels || []).map((p) => ({
    col_index: p.col_index,
    x: p.x,
    y: p.y,
    w: p.w,
    h: p.h,
    pieces: p.pieces,
    needs_site_confirm: p.needs_site_confirm,
  })),
)

const approvedScheme = computed(() => wall.value?.schemes.find((s) => s.id === wall.value?.approved_scheme_id))

async function cut(p) {
  busy.value = true
  try {
    const f = cutForms[p.id]
    await api(`/wall-panels/${p.id}/cut`, {
      method: 'POST',
      body: { measured_width_mm: Number(f.w), measured_height_mm: Number(f.h) },
    })
    toast.good(`${p.code} 裁切完成（实测 ${f.w}×${f.h}mm）`)
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = false
  }
}

async function issue() {
  const code = issueCode.value.trim()
  if (!code) return
  busy.value = true
  try {
    const res = await api('/wall-panels/issue', {
      method: 'POST',
      body: { scan_code: code, idempotency_key: `issue-${code}` },
    })
    if (res.already) toast.push(`${code} 已出件过（幂等，不重复生效）`)
    else toast.good(`${code} 已按位置清单出件`)
    issueCode.value = ''
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = false
  }
}

async function install() {
  const code = installCode.value.trim()
  if (!code) return
  busy.value = true
  try {
    const res = await api('/wall-panels/install', {
      method: 'POST',
      body: { scan_code: code, idempotency_key: `install-${code}` },
    })
    if (res.already) toast.push(`${code} 已签收过（同位置重复扫码，幂等忽略）`)
    else toast.good(`${code} 已签收至位置 x=${fmt(res.panel.x)}mm`)
    installCode.value = ''
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = false
  }
}

async function markMissing(p) {
  busy.value = true
  try {
    const res = await api(`/wall-panels/${p.id}/missing`, {
      method: 'POST',
      body: { reason: '现场少一块' },
    })
    toast.good(`已登记缺件并生成补做件 ${res.replacement.code}（原板保留真实记录）`)
    await load()
  } catch (e) {
    toast.bad(e.message)
  } finally {
    busy.value = false
  }
}

function openPanel(p) {
  drawerPanel.value = p
}

function fillIssue(p) {
  issueCode.value = p.code
}
function fillInstall(p) {
  installCode.value = p.code
}

onMounted(load)
</script>

<template>
  <div v-if="wall">
    <div class="page-head">
      <div class="grow">
        <h1>
          按位交付与签收 · {{ wall.name }}
          <span class="tag outline">v{{ wall.version }}</span>
          <span class="tag" :class="WALL_STATUS[wall.status]?.cls">{{ WALL_STATUS[wall.status]?.label }}</span>
        </h1>
        <p class="lead">
          生效排版：{{ approvedScheme?.label || '未批准' }}。一块物理板一张标签；仓库只按位置清单出件，
          现场扫码签到具体位置，同位置重复扫码幂等拦截。
        </p>
      </div>
      <router-link class="btn" :to="`/walls/${wallId}`">墙面绘制</router-link>
      <router-link class="btn" :to="`/walls/${wallId}/approve`">批准加工</router-link>
    </div>

    <div v-if="err" class="alert bad">{{ err }}</div>
    <div v-if="!wall.panels.length && !loading" class="alert info">
      还没有位置清单：请先在「批准加工」页由安装负责人批准一份排版。
    </div>

    <template v-else>
      <div class="grid g4" style="margin-bottom:16px">
        <div class="kpi">
          <div class="label">安装进度</div>
          <div class="value">{{ wall.progress.installed }}/{{ wall.progress.positions }}<span class="unit">处</span></div>
          <div class="progress-track"><div class="progress-fill" :style="{ width: wall.progress.percent + '%' }" /></div>
        </div>
        <div class="kpi">
          <div class="label">待加工 / 已裁</div>
          <div class="value">{{ wall.progress.pending }} / {{ wall.progress.cut }}<span class="unit">块</span></div>
        </div>
        <div class="kpi">
          <div class="label">已出件</div>
          <div class="value">{{ wall.progress.issued }}<span class="unit">块</span></div>
        </div>
        <div class="kpi">
          <div class="label">缺件 / 余件</div>
          <div class="value" :style="wall.progress.missing ? 'color:#b3261e' : ''">
            {{ wall.progress.missing }} / {{ wall.progress.surplus }}<span class="unit">块</span>
          </div>
          <div class="tiny muted">需现场确认 {{ wall.progress.site_confirm_pending }} 处</div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3 class="grow">墙面位置图（点击板片下钻）</h3></div>
        <div class="card-body">
          <WallCanvas
            :wall="wall"
            :panels="canvasPanels"
            :seams="approvedScheme?.seams || []"
            :openings="wall.openings"
            :socket-zones="wall.socket_zones"
            :status-by-col="statusByCol"
            :editable="false"
            @select-panel="(p) => openPanel(wall.panels.find((x) => x.col_index === p.col_index))"
          />
        </div>
      </div>

      <div class="grid g2">
        <div class="card" v-if="role === 'picker'">
          <div class="card-head"><h3 class="grow">仓库出件（按位置清单扫码）</h3></div>
          <div class="card-body">
            <div class="row tight">
              <input v-model="issueCode" class="scan-input" placeholder="扫面板标签码，如 WP-W-101-C01-…"
                     @keyup.enter="issue" />
              <button class="btn primary" :disabled="busy || !issueCode.trim()" @click="issue">出件</button>
            </div>
            <p class="tiny muted" style="margin-top:8px">
              只接受当前批准清单内、已裁切好的板；余件与未裁板会被 409 拒绝。
            </p>
          </div>
        </div>

        <div class="card" v-if="role === 'site' || role === 'installer'">
          <div class="card-head"><h3 class="grow">现场按位签收（扫码到具体位置）</h3></div>
          <div class="card-body">
            <div class="row tight">
              <input v-model="installCode" class="scan-input" placeholder="扫面板标签码确认到具体位置"
                     @keyup.enter="install" />
              <button class="btn primary" :disabled="busy || !installCode.trim()" @click="install">签收</button>
            </div>
            <p class="tiny muted" style="margin-top:8px">
              同一块板重复扫幂等返回；同位置已被签收时另一块板不得重复签到。
            </p>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h3 class="grow">位置清单（{{ wall.panels.length }} 处）</h3>
          <span class="tiny muted">裁切 → 出件 → 签收 逐步推进</span>
        </div>
        <div class="card-body tight">
          <table>
            <thead>
              <tr>
                <th>位置</th><th>标签码</th><th>净尺寸</th><th>实测裁切</th><th>来源板</th><th>状态</th><th style="width:220px">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in wall.panels" :key="p.id">
                <td class="num" @click="openPanel(p)" style="cursor:pointer">
                  第{{ p.col_index + 1 }}列 · x={{ fmt(p.x) }}
                  <span v-if="p.needs_site_confirm" class="tag amber">需现场确认</span>
                </td>
                <td class="mono tiny">{{ p.code }}</td>
                <td class="num">{{ fmt(p.w) }}×{{ fmt(p.h) }}</td>
                <td>
                  <template v-if="p.status === 'pending' && role === 'cutter'">
                    <div class="row tight">
                      <input v-model.number="cutForms[p.id].w" type="number" class="mini" style="width:70px" />
                      ×
                      <input v-model.number="cutForms[p.id].h" type="number" class="mini" style="width:70px" />
                    </div>
                  </template>
                  <template v-else-if="p.measured_width_mm">
                    <span class="num">{{ fmt(p.measured_width_mm) }}×{{ fmt(p.measured_height_mm) }}</span>
                  </template>
                  <span v-else class="muted tiny">待裁</span>
                </td>
                <td class="mono tiny">{{ p.board_tag || '—' }}</td>
                <td><span class="tag" :class="PANEL_STATUS[p.status]?.cls">{{ PANEL_STATUS[p.status]?.label }}</span></td>
                <td style="text-align:right">
                  <div class="row tight" style="justify-content:flex-end">
                    <button v-if="p.status === 'pending' && role === 'cutter'" class="btn primary sm"
                            :disabled="busy" @click="cut(p)">裁切完成</button>
                    <button v-if="p.status === 'cut' && role === 'picker'" class="btn sm" @click="fillIssue(p)">去出件</button>
                    <button v-if="p.status === 'issued' && (role === 'site' || role === 'installer')"
                            class="btn sm" @click="fillInstall(p)">去签收</button>
                    <button v-if="['cut', 'issued'].includes(p.status) && role === 'installer'"
                            class="btn danger sm" :disabled="busy" @click="markMissing(p)">现场少一块</button>
                    <button class="btn ghost sm" @click="openPanel(p)">下钻</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="grid g2">
        <div class="card" v-if="wall.remake_tasks.length || wall.missing_panels.length">
          <div class="card-head"><h3 class="grow" style="color:#b3261e">缺件与补做</h3></div>
          <div class="card-body tight">
            <table>
              <thead><tr><th>任务</th><th>说明</th><th>状态</th></tr></thead>
              <tbody>
                <tr v-for="t in wall.remake_tasks" :key="t.id">
                  <td class="num">#{{ t.id }}</td>
                  <td class="small">{{ t.detail }}</td>
                  <td><span class="tag" :class="t.status === 'closed' ? 'green' : 'red'">
                    {{ t.status === 'closed' ? '已关闭' : '待补做' }}
                  </span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="card" v-if="wall.surplus_panels.length">
          <div class="card-head"><h3 class="grow" style="color:#a45b00">余件（保留真实尺寸，不在出件清单）</h3></div>
          <div class="card-body tight">
            <table>
              <thead><tr><th>标签码</th><th>净尺寸</th><th>实测</th><th>来源板</th></tr></thead>
              <tbody>
                <tr v-for="p in wall.surplus_panels" :key="p.id">
                  <td class="mono tiny">{{ p.code }}</td>
                  <td class="num">{{ fmt(p.w) }}×{{ fmt(p.h) }}</td>
                  <td class="num">{{ p.measured_width_mm ? `${fmt(p.measured_width_mm)}×${fmt(p.measured_height_mm)}` : '—' }}</td>
                  <td class="mono tiny">{{ p.board_tag || '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </template>

    <PanelDrawer v-if="drawerPanel" :panel="drawerPanel" :wall="wall" @close="drawerPanel = null" />
  </div>
  <div v-else-if="loading" class="empty"><span class="spinner" /> 加载中…</div>
  <div v-else class="alert bad">{{ err }}</div>
</template>

<style scoped>
.progress-track {
  height: 6px;
  border-radius: 4px;
  background: var(--line-2);
  overflow: hidden;
  margin-top: 6px;
}
.progress-fill {
  height: 100%;
  background: var(--good);
  transition: width 0.3s;
}
.scan-input {
  flex: 1;
  padding: 8px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  font-family: var(--mono);
  font-size: 13px;
}
.mini {
  padding: 4px 6px;
  border: 1px solid var(--line);
  border-radius: 6px;
  font-size: 12px;
  font-family: var(--mono);
}
</style>
