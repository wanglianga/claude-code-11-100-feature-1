<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, fmt, fmtArea, GRAIN_LABELS, PANEL_STATUS, SCHEME_STATUS, WALL_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'
import WallCanvas from '../components/WallCanvas.vue'
import PanelDrawer from '../components/PanelDrawer.vue'

const auth = useAuth()
const toast = useToast()
const route = useRoute()
const wallId = route.params.id

const wall = ref(null)
const previews = ref({}) // scheme_id -> approve-preview
const loading = ref(true)
const err = ref('')
const approving = ref(0)
const approveResult = ref(null)
const selectedSchemeId = ref(null)
const drawerPanel = ref(null)

const isInstaller = computed(() => auth.role === 'installer')

async function load() {
  loading.value = true
  err.value = ''
  try {
    const d = await api(`/walls/${wallId}`) // 始终取当前墙面与当前排版
    wall.value = d
    selectedSchemeId.value = d.approved_scheme_id || d.schemes.find((s) => s.feasible)?.id || d.schemes[0]?.id || null
    const map = {}
    for (const s of d.schemes) {
      map[s.id] = await api(`/walls/${wallId}/schemes/${s.id}/approve-preview`)
    }
    previews.value = map
  } catch (e) {
    err.value = e.message
  } finally {
    loading.value = false
  }
}

async function approve(s) {
  approving.value = s.id
  approveResult.value = null
  try {
    const res = await api(`/walls/${wallId}/schemes/${s.id}/approve`, {
      method: 'POST',
      body: { wall_version: wall.value.version }, // 携带当前版本；旧标签页提交会被 409 拒绝
    })
    approveResult.value = { scheme: s.label, ...res }
    toast.good(`「${s.label}」已批准生效，位置清单已生成`)
    await load()
  } catch (e) {
    if (e.code === 'wall_changed') {
      toast.bad(`${e.message}（已为你刷新到当前墙面）`)
      await load()
    } else if (e.code === 'layout_invalid') {
      toast.bad(e.message)
    } else if (e.code === 'installed_position_conflict') {
      toast.bad(e.message)
    } else {
      toast.bad(e.message)
    }
  } finally {
    approving.value = 0
  }
}

const scheme = computed(() => wall.value?.schemes.find((s) => s.id === selectedSchemeId.value) || null)
const badSeams = computed(() =>
  (scheme.value?.violations || []).filter((v) => v.code === 'seam_in_socket_zone').map((v) => v.seam),
)

function openPanel(p) {
  drawerPanel.value = p
}

onMounted(load)
</script>

<template>
  <div v-if="wall">
    <div class="page-head">
      <div class="grow">
        <h1>
          批准加工 · {{ wall.name }}
          <span class="tag outline">当前墙面 v{{ wall.version }}</span>
          <span class="tag" :class="WALL_STATUS[wall.status]?.cls">{{ WALL_STATUS[wall.status]?.label }}</span>
        </h1>
        <p class="lead">
          净 {{ fmt(wall.net_width_mm) }}×{{ fmt(wall.net_height_mm) }}mm · 纹理{{ GRAIN_LABELS[wall.grain] }} ·
          边条≥{{ wall.edge_min_mm }}mm · {{ wall.openings.length }} 处开口 ·
          {{ wall.socket_zones.length }} 处插座禁缝区。批准后生成每块安装板的尺寸、来源板号与墙面位置；
          墙面修订只让尚未加工的位置重新确认，已裁板保留真实尺寸重新匹配或列为余件。
        </p>
      </div>
      <router-link class="btn" :to="`/walls/${wallId}`">墙面绘制</router-link>
      <router-link class="btn" :to="`/walls/${wallId}/install`">按位交付 →</router-link>
    </div>

    <div v-if="err" class="alert bad">{{ err }}</div>

    <div v-if="approveResult" class="alert good">
      <div class="t">「{{ approveResult.scheme }}」已批准（墙面 v{{ approveResult.wall_version }}）</div>
      <div class="small">
        重匹配保留 {{ approveResult.adopted.length }} 块 · 新位置 {{ approveResult.new_panels.length }} 处 ·
        余件 {{ approveResult.surplus.length }} 块 · 物理板 {{ approveResult.metrics.physical_boards }} 张 ·
        裁切 {{ approveResult.metrics.total_cuts }} 刀
      </div>
    </div>

    <div class="card" v-if="scheme">
      <div class="card-head">
        <h3 class="grow">当前墙面 · {{ scheme.label }}</h3>
        <span class="muted tiny">批准人看到的始终是当前墙面与当前排版；旧标签页提交将被拒绝（409 wall_changed）</span>
      </div>
      <div class="card-body">
        <WallCanvas
          :wall="wall"
          :panels="scheme.panels"
          :seams="scheme.seams"
          :bad-seams="badSeams"
          :openings="wall.openings"
          :socket-zones="wall.socket_zones"
          :editable="false"
          @select-panel="() => {}"
        />
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3 class="grow">排版方案与批准</h3></div>
      <div class="card-body tight">
        <table>
          <thead>
            <tr>
              <th>方案</th>
              <th class="r">物理板</th>
              <th class="r">修宽/裁切</th>
              <th class="r">净面积</th>
              <th>批准影响（预演）</th>
              <th>校验</th>
              <th style="width:150px"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in wall.schemes" :key="s.id" :class="{ sel: s.id === selectedSchemeId }"
                @click="selectedSchemeId = s.id" style="cursor:pointer">
              <td>
                <div style="font-weight:600">{{ s.label }}</div>
                <span class="tag sm" :class="SCHEME_STATUS[s.status]?.cls">{{ SCHEME_STATUS[s.status]?.label }}</span>
              </td>
              <td class="num r">{{ s.metrics.physical_boards }}</td>
              <td class="num r">{{ s.metrics.trim_cuts }} / {{ s.metrics.total_cuts }}</td>
              <td class="num r">{{ fmtArea(s.metrics.net_area_mm2) }}</td>
              <td class="tiny">
                <template v-if="previews[s.id]">
                  <span v-if="previews[s.id].installed_conflicts.length" style="color:#b3261e">
                    {{ previews[s.id].installed_conflicts.length }} 处已安装位置冲突
                  </span>
                  <span v-else>
                    重匹配 {{ previews[s.id].would_rematch }} · 新位置 {{ previews[s.id].new_positions }} ·
                    余件 {{ previews[s.id].would_surplus }}
                  </span>
                </template>
              </td>
              <td>
                <span v-if="s.feasible" class="tag green">可制造</span>
                <span v-else class="tag red" :title="s.violations.map((v) => v.message).join('；')">
                  {{ s.violations.length }} 处违规
                </span>
              </td>
              <td style="text-align:right">
                <button
                  v-if="isInstaller"
                  class="btn primary sm"
                  :disabled="!s.feasible || approving === s.id || (previews[s.id]?.installed_conflicts || []).length > 0"
                  @click.stop="approve(s)"
                >
                  <span v-if="approving === s.id" class="spinner" />批准此排版
                </button>
                <span v-else class="muted tiny">需安装负责人</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="card" v-if="wall.panels.length">
      <div class="card-head">
        <h3 class="grow">位置清单（{{ wall.panels.length }} 处）</h3>
        <span class="tiny muted">仓库只能按此清单出件 · 点击行下钻板片</span>
      </div>
      <div class="card-body tight">
        <table>
          <thead>
            <tr>
              <th>位置</th><th>标签码</th><th>净尺寸</th><th>实测</th><th>来源板</th>
              <th class="r">几何片</th><th class="r">净面积</th><th>状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="p in wall.panels" :key="p.id" @click="openPanel(p)" style="cursor:pointer">
              <td class="num">第{{ p.col_index + 1 }}列 · x={{ fmt(p.x) }}</td>
              <td class="mono tiny">{{ p.code }}</td>
              <td class="num">{{ fmt(p.w) }}×{{ fmt(p.h) }}</td>
              <td class="num">
                <template v-if="p.measured_width_mm">{{ fmt(p.measured_width_mm) }}×{{ fmt(p.measured_height_mm) }}</template>
                <span v-else class="muted">—</span>
              </td>
              <td class="mono tiny">{{ p.board_tag || '—' }}</td>
              <td class="num r">{{ p.pieces.length }}</td>
              <td class="num r">{{ fmtArea(p.net_area_mm2) }}</td>
              <td>
                <span class="tag" :class="PANEL_STATUS[p.status]?.cls">{{ PANEL_STATUS[p.status]?.label }}</span>
                <span v-if="p.needs_site_confirm" class="tag amber">需现场确认</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="card" v-if="wall.surplus_panels.length">
      <div class="card-head">
        <h3 class="grow" style="color:#a45b00">余件（{{ wall.surplus_panels.length }} 块 · 保留真实尺寸）</h3>
      </div>
      <div class="card-body tight">
        <table>
          <thead>
            <tr><th>标签码</th><th>原位置</th><th>净尺寸</th><th>实测</th><th>来源板</th><th>状态</th></tr>
          </thead>
          <tbody>
            <tr v-for="p in wall.surplus_panels" :key="p.id">
              <td class="mono tiny">{{ p.code }}</td>
              <td class="num">第{{ p.col_index + 1 }}列 · x={{ fmt(p.x) }}</td>
              <td class="num">{{ fmt(p.w) }}×{{ fmt(p.h) }}</td>
              <td class="num">{{ p.measured_width_mm ? `${fmt(p.measured_width_mm)}×${fmt(p.measured_height_mm)}` : '—' }}</td>
              <td class="mono tiny">{{ p.board_tag || '—' }}</td>
              <td><span class="tag gray">余件</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <PanelDrawer v-if="drawerPanel" :panel="drawerPanel" :wall="wall" @close="drawerPanel = null" />
  </div>
  <div v-else-if="loading" class="empty"><span class="spinner" /> 加载中…</div>
  <div v-else class="alert bad">{{ err }}</div>
</template>

<style scoped>
.sel {
  background: var(--brand-soft);
}
.tag.sm {
  font-size: 10.5px;
  padding: 0 6px;
}
</style>
