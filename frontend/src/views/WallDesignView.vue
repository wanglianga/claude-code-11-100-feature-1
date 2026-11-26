<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, fmt, fmtArea, GRAIN_LABELS, SCHEME_STATUS, WALL_STATUS } from '../lib/api'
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
const selectedSchemeId = ref(null)
const drawerPanel = ref(null)
const editResult = ref(null) // 边界编辑前后结果

const isDesigner = computed(() => auth.role === 'designer')

async function load(keepSelection = true) {
  loading.value = true
  err.value = ''
  try {
    const d = await api(`/walls/${wallId}`)
    wall.value = d
    const prev = selectedSchemeId.value
    const approved = d.schemes.find((s) => s.id === d.approved_scheme_id)
    const keep = keepSelection && d.schemes.find((s) => s.id === prev)
    selectedSchemeId.value = (keep || approved || d.schemes[0])?.id ?? null
    syncWallForm()
  } catch (e) {
    err.value = e.message
  } finally {
    loading.value = false
  }
}

const scheme = computed(() => wall.value?.schemes.find((s) => s.id === selectedSchemeId.value) || null)
const badSeams = computed(() =>
  (scheme.value?.violations || []).filter((v) => v.code === 'seam_in_socket_zone').map((v) => v.seam),
)

// ------------------------------------------------------------------ 墙面参数
const wallForm = reactive({ net_width_mm: 0, net_height_mm: 0, edge_min_mm: 0, grain: 'vertical' })
function syncWallForm() {
  if (!wall.value) return
  wallForm.net_width_mm = wall.value.net_width_mm
  wallForm.net_height_mm = wall.value.net_height_mm
  wallForm.edge_min_mm = wall.value.edge_min_mm
  wallForm.grain = wall.value.grain
}

async function saveWallParams() {
  try {
    const res = await api(`/walls/${wallId}`, {
      method: 'PATCH',
      body: { base_version: wall.value.version, ...wallForm },
    })
    editResult.value = res
    toast.good(`墙面参数已更新 → v${res.version}`)
    await load()
  } catch (e) {
    toast.bad(e.message)
    await load()
  }
}

// ------------------------------------------------------------------ 开口编辑
const openingForm = reactive({ id: 'O2', label: '门洞', x: 3600, y: 0, w: 900, h: 2100 })

async function addOpening() {
  try {
    const res = await api(`/walls/${wallId}/openings`, { method: 'POST', body: { ...openingForm } })
    editResult.value = res
    openingForm.id = `O${(wall.value?.openings.length || 0) + 2}`
    toast.good(`开口已加入，墙面 → v${res.version}`)
    await load()
  } catch (e) {
    toast.bad(e.message)
  }
}

async function patchOpening(id, patch, silent = false) {
  try {
    const res = await api(`/walls/${wallId}/openings/${id}`, { method: 'PATCH', body: patch })
    editResult.value = res
    if (!silent) toast.good(`开口 ${id} 已更新，按实际几何重算 → v${res.version}`)
    await load()
  } catch (e) {
    toast.bad(e.message)
    await load()
  }
}

async function onDragOpening(id, rect) {
  await patchOpening(id, rect)
}

async function deleteOpening(id) {
  try {
    const res = await api(`/walls/${wallId}/openings/${id}`, { method: 'DELETE' })
    editResult.value = res
    toast.good(`开口 ${id} 已删除 → v${res.version}`)
    await load()
  } catch (e) {
    toast.bad(e.message)
  }
}

// ---------------------------------------------------------------- 插座禁缝区
const socketForm = reactive({ id: 'S1', label: '插座', x: 2000, width: 100 })

async function addSocket() {
  try {
    const res = await api(`/walls/${wallId}/socket-zones`, { method: 'POST', body: { ...socketForm } })
    editResult.value = res
    toast.good(`禁缝区已加入 → v${res.version}，各排版已重新校验缝线`)
    await load()
  } catch (e) {
    toast.bad(e.message)
  }
}

async function deleteSocket(id) {
  try {
    const res = await api(`/walls/${wallId}/socket-zones/${id}`, { method: 'DELETE' })
    editResult.value = res
    toast.good(`禁缝区已删除 → v${res.version}`)
    await load()
  } catch (e) {
    toast.bad(e.message)
  }
}

// ------------------------------------------------------------------ 排版方案
async function createScheme(strategy) {
  try {
    const s = await api(`/walls/${wallId}/schemes`, { method: 'POST', body: { strategy } })
    toast.good(`已生成「${s.label}」`)
    await load()
    selectedSchemeId.value = s.id
  } catch (e) {
    toast.bad(e.message)
  }
}

const manualCols = ref([])
const manualLabel = ref('手工排版')

function startManualEdit() {
  manualCols.value = [...(scheme.value?.columns || [])]
  manualLabel.value = `${scheme.value?.label || '排版'} · 手工调整`
}

async function saveManualAsNew() {
  try {
    const s = await api(`/walls/${wallId}/schemes`, {
      method: 'POST',
      body: { strategy: 'manual', label: manualLabel.value, columns: manualCols.value.map(Number) },
    })
    toast.good(`手工排版已保存（两种布局均保留，可比较后选择）`)
    await load()
    selectedSchemeId.value = s.id
  } catch (e) {
    toast.bad(e.message)
  }
}

async function saveManualColumns() {
  try {
    const s = await api(`/walls/${wallId}/schemes/${scheme.value.id}`, {
      method: 'PATCH',
      body: { columns: manualCols.value.map(Number) },
    })
    toast.good('板列已更新')
    await load()
    selectedSchemeId.value = s.id
  } catch (e) {
    toast.bad(e.message)
  }
}

async function removeScheme(s) {
  try {
    await api(`/walls/${wallId}/schemes/${s.id}`, { method: 'DELETE' })
    toast.good(`已删除草稿「${s.label}」`)
    await load(false)
  } catch (e) {
    toast.bad(e.message)
  }
}

const manualTotal = computed(() => manualCols.value.reduce((a, b) => a + (Number(b) || 0), 0))

function selectPanel(p) {
  // 用当前方案的计算面板 + 墙面板规格下钻裁件图
  drawerPanel.value = { ...p, leftovers: p.leftovers || [] }
}

const metricRows = computed(() => {
  if (!wall.value) return []
  return wall.value.schemes.map((s) => ({ ...s }))
})

onMounted(load)
</script>

<template>
  <div v-if="wall">
    <div class="page-head">
      <div class="grow">
        <h1>
          墙面绘制 · {{ wall.name }}
          <span class="tag outline">v{{ wall.version }}</span>
          <span class="tag" :class="WALL_STATUS[wall.status]?.cls">{{ WALL_STATUS[wall.status]?.label }}</span>
        </h1>
        <p class="lead">
          净 {{ fmt(wall.net_width_mm) }}×{{ fmt(wall.net_height_mm) }}mm · 板料
          {{ wall.board_width_mm }}×{{ wall.board_height_mm }}mm · 纹理{{ GRAIN_LABELS[wall.grain] }}（禁止旋转）·
          边条≥{{ wall.edge_min_mm }}mm。几何表示：矩形集合分解 —— 一块物理板可含多个几何片，
          但领料/交付标签只打在物理板上。
        </p>
      </div>
      <router-link class="btn" :to="`/walls/${wallId}/approve`">批准加工 →</router-link>
      <router-link class="btn" :to="`/walls/${wallId}/install`">按位交付 →</router-link>
    </div>

    <div v-if="err" class="alert bad">{{ err }}</div>

    <div v-if="editResult" class="alert info small">
      <div class="t">边界编辑已重算（墙面 v{{ editResult.version }}）—— 编辑前 → 编辑后</div>
      <div v-for="(after, sid) in editResult.after" :key="sid" class="tiny">
        {{ after.label }}：净面积 {{ fmtArea(editResult.before[sid].net_area_mm2) }} →
        <b>{{ fmtArea(after.net_area_mm2) }}</b> · 几何片 {{ editResult.before[sid].geometry_pieces }} →
        <b>{{ after.geometry_pieces }}</b> · 裁切 {{ editResult.before[sid].total_cuts }} →
        <b>{{ after.total_cuts }}</b>
        <span v-if="!after.feasible" style="color:#b3261e"> · 现有 {{ after.violation_count }} 处违规</span>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <h3 class="grow">平面图 · {{ scheme?.label || '未选择排版' }}</h3>
        <span v-if="scheme && !scheme.feasible" class="tag red">存在违规，不可批准</span>
        <span v-else-if="scheme" class="tag green">可制造</span>
        <span v-if="isDesigner" class="muted tiny">拖动开口边缘手柄改孔边界，松手重算</span>
      </div>
      <div class="card-body">
        <WallCanvas
          v-if="scheme"
          :wall="wall"
          :panels="scheme.panels"
          :seams="scheme.seams"
          :bad-seams="badSeams"
          :openings="wall.openings"
          :socket-zones="wall.socket_zones"
          :editable="isDesigner"
          :selected-col="drawerPanel?.col_index ?? -1"
          @select-panel="selectPanel"
          @drag-opening="onDragOpening"
        />
        <div v-else class="empty">还没有排版方案，先在下方生成。</div>
        <div v-if="scheme" class="geom-strip tiny">
          <span>物理板 <b>{{ scheme.metrics.physical_boards }}</b> 张</span>
          <span>几何片 <b>{{ scheme.metrics.geometry_pieces }}</b> 片</span>
          <span>
            相交检查
            <b :style="scheme.metrics.overlap_free ? 'color:var(--good)' : 'color:var(--bad)'">
              {{ scheme.metrics.overlap_free ? '无重叠 ✓' : '存在重叠 ✗' }}
            </b>
          </span>
          <span>
            面积守恒
            <b :style="scheme.metrics.area_balanced ? 'color:var(--good)' : 'color:var(--bad)'">
              {{ scheme.metrics.area_balanced ? '净铺装 = 墙面 − 洞口 ✓' : '不平衡 ✗' }}
            </b>
          </span>
          <span>需现场确认 {{ scheme.metrics.site_confirm_positions.length }} 处</span>
          <span class="muted">一块物理板可含多个几何片，领料/交付标签只打在物理板上</span>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <h3 class="grow">排版比较（两种布局均保留，可比较后选择）</h3>
        <div class="row tight" v-if="isDesigner">
          <button class="btn sm" @click="createScheme('uniform')">＋ 均匀分缝</button>
          <button class="btn sm" @click="createScheme('full_board')">＋ 整板对称边条</button>
          <button class="btn sm" @click="startManualEdit">＋ 手工板列</button>
        </div>
      </div>
      <div class="card-body tight">
        <table>
          <thead>
            <tr>
              <th>方案</th>
              <th>板列 (mm)</th>
              <th class="r">物理板</th>
              <th class="r">几何片</th>
              <th class="r">修宽</th>
              <th class="r">裁切合计</th>
              <th>缝线位置</th>
              <th class="r">净面积</th>
              <th>校验</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in metricRows" :key="s.id" :class="{ 'row-selected': s.id === selectedSchemeId }"
                @click="selectedSchemeId = s.id" style="cursor:pointer">
              <td>
                <div style="font-weight:600">{{ s.label }}</div>
                <div class="tiny muted">
                  <span class="tag sm" :class="SCHEME_STATUS[s.status]?.cls">{{ SCHEME_STATUS[s.status]?.label }}</span>
                  <span v-if="s.stale" class="tag amber">墙面已修订</span>
                </div>
              </td>
              <td class="num tiny">{{ s.columns.join(' / ') }}</td>
              <td class="num r">{{ s.metrics.physical_boards }}</td>
              <td class="num r">{{ s.metrics.geometry_pieces }}</td>
              <td class="num r">{{ s.metrics.trim_cuts }}</td>
              <td class="num r">{{ s.metrics.total_cuts }}</td>
              <td class="num tiny">{{ s.seams.join(' · ') }}</td>
              <td class="num r">{{ fmtArea(s.metrics.net_area_mm2) }}</td>
              <td>
                <span v-if="s.feasible" class="tag green">可制造</span>
                <span v-else class="tag red">{{ s.violations.length }} 处违规</span>
              </td>
              <td style="text-align:right">
                <button
                  v-if="isDesigner && s.status === 'draft' && wall.schemes.length > 1"
                  class="btn sm ghost"
                  @click.stop="removeScheme(s)"
                >删</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-if="scheme && scheme.violations.length" class="card">
      <div class="card-head"><h3 class="grow" style="color:#b3261e">当前方案违规项</h3></div>
      <div class="card-body">
        <div v-for="(v, i) in scheme.violations" :key="i" class="alert bad small" style="margin-bottom:6px">
          <code>{{ v.code }}</code> · {{ v.message }}
        </div>
      </div>
    </div>

    <div class="grid g2">
      <div class="card">
        <div class="card-head">
          <h3 class="grow">开口矩形（洞口空白不计入铺装面积）</h3>
        </div>
        <div class="card-body stack">
          <table v-if="wall.openings.length">
            <thead>
              <tr><th>编号/名称</th><th>x</th><th>y</th><th>宽</th><th>高</th><th></th></tr>
            </thead>
            <tbody>
              <tr v-for="o in wall.openings" :key="o.id">
                <td><b>{{ o.id }}</b> <span class="muted tiny">{{ o.label }}</span></td>
                <td v-for="k in ['x', 'y', 'w', 'h']" :key="k">
                  <input
                    class="cell-input"
                    type="number"
                    :value="o[k]"
                    :disabled="!isDesigner"
                    @change="(e) => isDesigner && patchOpening(o.id, { [k]: Number(e.target.value) })"
                  />
                </td>
                <td style="text-align:right">
                  <button v-if="isDesigner" class="btn sm ghost" @click="deleteOpening(o.id)">删除</button>
                </td>
              </tr>
            </tbody>
          </table>
          <p v-else class="muted small">暂无开口。</p>
          <div v-if="isDesigner" class="row tight" style="flex-wrap:wrap">
            <input v-model="openingForm.id" class="mini" style="width:56px" title="编号" />
            <input v-model="openingForm.label" class="mini" style="width:90px" title="名称" />
            <input v-model.number="openingForm.x" type="number" class="mini" style="width:84px" title="x" placeholder="x" />
            <input v-model.number="openingForm.y" type="number" class="mini" style="width:84px" title="y" placeholder="y" />
            <input v-model.number="openingForm.w" type="number" class="mini" style="width:84px" title="宽" placeholder="宽" />
            <input v-model.number="openingForm.h" type="number" class="mini" style="width:84px" title="高" placeholder="高" />
            <button class="btn sm" @click="addOpening">＋ 加开口</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h3 class="grow">插座禁缝区（缝线不得落入，含边界）</h3>
        </div>
        <div class="card-body stack">
          <table v-if="wall.socket_zones.length">
            <thead>
              <tr><th>编号/名称</th><th>横向位置 x</th><th>宽度</th><th>覆盖区间</th><th></th></tr>
            </thead>
            <tbody>
              <tr v-for="z in wall.socket_zones" :key="z.id">
                <td><b>{{ z.id }}</b> <span class="muted tiny">{{ z.label }}</span></td>
                <td class="num">{{ fmt(z.x) }}</td>
                <td class="num">{{ fmt(z.width) }}</td>
                <td class="num">{{ fmt(z.x) }}–{{ fmt(z.x + z.width) }}mm</td>
                <td style="text-align:right">
                  <button v-if="isDesigner" class="btn sm ghost" @click="deleteSocket(z.id)">删除</button>
                </td>
              </tr>
            </tbody>
          </table>
          <p v-else class="muted small">暂无禁缝区。例题：在横向 2000mm 处加入宽 100mm 的插座禁缝区。</p>
          <div v-if="isDesigner" class="row tight" style="flex-wrap:wrap">
            <input v-model="socketForm.id" class="mini" style="width:56px" title="编号" />
            <input v-model="socketForm.label" class="mini" style="width:90px" title="名称" />
            <input v-model.number="socketForm.x" type="number" class="mini" style="width:96px" title="x" placeholder="横向位置" />
            <input v-model.number="socketForm.width" type="number" class="mini" style="width:76px" title="宽" placeholder="宽度" />
            <button class="btn sm" @click="addSocket">＋ 加禁缝区</button>
          </div>
        </div>

        <div class="card-head" style="border-top:1px solid var(--line-2)"><h3 class="grow">墙面参数</h3></div>
        <div class="card-body">
          <div class="grid g4">
            <div class="field"><label>净宽 mm</label><input v-model.number="wallForm.net_width_mm" type="number" :disabled="!isDesigner" /></div>
            <div class="field"><label>净高 mm</label><input v-model.number="wallForm.net_height_mm" type="number" :disabled="!isDesigner" /></div>
            <div class="field"><label>边条最小宽度</label><input v-model.number="wallForm.edge_min_mm" type="number" :disabled="!isDesigner" /></div>
            <div class="field">
              <label>纹理方向</label>
              <select v-model="wallForm.grain" :disabled="!isDesigner">
                <option value="vertical">竖向</option>
                <option value="horizontal">横向</option>
                <option value="none">无纹理</option>
              </select>
            </div>
          </div>
          <div v-if="isDesigner" class="row" style="justify-content:flex-end;margin-top:10px">
            <button class="btn primary sm" @click="saveWallParams">保存参数（v{{ wall.version}} → v{{ wall.version + 1 }}）</button>
          </div>
        </div>
      </div>
    </div>

    <div v-if="isDesigner && manualCols.length" class="card">
      <div class="card-head">
        <h3 class="grow">手工板列编辑</h3>
        <span class="tiny muted">合计 {{ fmt(manualTotal) }}mm / 净宽 {{ fmt(wall.net_width_mm) }}mm</span>
      </div>
      <div class="card-body stack">
        <div class="row tight" style="flex-wrap:wrap">
          <div v-for="(c, i) in manualCols" :key="i" class="col-edit">
            <label class="tiny muted">第{{ i + 1 }}列</label>
            <input v-model.number="manualCols[i]" type="number" min="1" class="mini" style="width:88px" />
            <button class="btn sm ghost" @click="manualCols.splice(i, 1)" :disabled="manualCols.length <= 1">×</button>
          </div>
          <button class="btn sm" @click="manualCols.push(1000)">＋ 加列</button>
        </div>
        <div class="row tight">
          <input v-model="manualLabel" class="mini" style="width:280px" placeholder="方案名称" />
          <button
            v-if="scheme && scheme.strategy === 'manual' && scheme.status === 'draft'"
            class="btn primary sm"
            @click="saveManualColumns"
          >保存到当前方案</button>
          <button class="btn sm" @click="saveManualAsNew">另存为新方案</button>
          <button class="btn ghost sm" @click="manualCols = []">取消</button>
        </div>
        <div class="alert info small">
          边条不得小于 {{ wall.edge_min_mm }}mm；列宽超过板宽 {{ wall.board_width_mm }}mm 需横放板材，
          纹理{{ GRAIN_LABELS[wall.grain] }}时{{ wall.grain === 'none' ? '允许' : '禁止' }}。
        </div>
      </div>
    </div>

    <PanelDrawer v-if="drawerPanel" :panel="drawerPanel" :wall="wall" @close="drawerPanel = null" />
  </div>
  <div v-else-if="loading" class="empty"><span class="spinner" /> 加载中…</div>
  <div v-else class="alert bad">{{ err }}</div>
</template>

<style scoped>
.geom-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: center;
  margin-top: 10px;
  padding: 8px 12px;
  background: var(--bg);
  border: 1px solid var(--line-2);
  border-radius: 8px;
  color: var(--ink-2);
}
.row-selected {
  background: var(--brand-soft);
}
.cell-input {
  width: 72px;
  padding: 3px 6px;
  border: 1px solid var(--line);
  border-radius: 6px;
  font-family: var(--mono);
  font-size: 12px;
}
.mini {
  padding: 5px 8px;
  border: 1px solid var(--line);
  border-radius: 6px;
  font-size: 12.5px;
}
.col-edit {
  display: flex;
  align-items: center;
  gap: 4px;
}
.tag.sm {
  font-size: 10.5px;
  padding: 0 6px;
}
</style>
