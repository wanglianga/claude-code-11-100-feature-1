<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, fmt, GRAIN_LABELS, WALL_STATUS } from '../lib/api'
import { useAuth, useToast } from '../stores'

const auth = useAuth()
const toast = useToast()
const router = useRouter()
const walls = ref([])
const boards = ref({ summary: {}, boards: [] })
const loading = ref(true)
const err = ref('')
const showForm = ref(false)
const creating = ref(false)

const form = reactive({
  code: 'W-102',
  name: '样板间东墙',
  project: '滨江样板间',
  net_width_mm: 5000,
  net_height_mm: 2400,
  board_width_mm: 1200,
  board_height_mm: 2400,
  grain: 'vertical',
  edge_min_mm: 400,
})

async function load() {
  loading.value = true
  err.value = ''
  try {
    const [w, b] = await Promise.all([api('/walls'), api('/wall-panels/boards/stock')])
    walls.value = w.walls
    boards.value = b
  } catch (e) {
    err.value = e.message
  } finally {
    loading.value = false
  }
}

async function create() {
  creating.value = true
  try {
    const res = await api('/walls', {
      method: 'POST',
      body: { ...form, openings: [], socket_zones: [] },
    })
    toast.good(`墙面 ${res.code} 已创建（v${res.version}）`)
    showForm.value = false
    router.push(`/walls/${res.id}`)
  } catch (e) {
    toast.bad(e.message)
  } finally {
    creating.value = false
  }
}

function open(w) {
  if (auth.role === 'installer') return router.push(`/walls/${w.id}/approve`)
  if (['picker', 'cutter', 'site'].includes(auth.role)) return router.push(`/walls/${w.id}/install`)
  router.push(`/walls/${w.id}`)
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div class="grow">
        <h1>墙面铺装与按位交付</h1>
        <p class="lead">
          设计员绘制墙面净尺寸、开口与插座禁缝区并编辑板列；安装负责人批准后生成每块安装板的
          尺寸、来源板号与墙面位置；仓库只按位置清单出件，现场扫码签到具体位置。
          装饰缝已在净尺寸中扣除，全程按板材净覆盖计算。
        </p>
      </div>
      <button v-if="auth.role === 'designer'" class="btn primary" @click="showForm = !showForm">
        {{ showForm ? '收起' : '＋ 新建墙面' }}
      </button>
    </div>

    <div v-if="err" class="alert bad">{{ err }}</div>

    <div v-if="showForm" class="card" style="margin-bottom:16px">
      <div class="card-head"><h3 class="grow">新建墙面（虚构资料）</h3></div>
      <div class="card-body stack">
        <div class="grid g4">
          <div class="field"><label>墙面编号</label><input v-model="form.code" /></div>
          <div class="field"><label>名称</label><input v-model="form.name" /></div>
          <div class="field"><label>项目</label><input v-model="form.project" /></div>
          <div class="field">
            <label>纹理方向</label>
            <select v-model="form.grain">
              <option value="vertical">竖向（禁止旋转）</option>
              <option value="horizontal">横向（禁止旋转）</option>
              <option value="none">无纹理（允许旋转）</option>
            </select>
          </div>
          <div class="field"><label>净宽 mm</label><input v-model.number="form.net_width_mm" type="number" min="1" /></div>
          <div class="field"><label>净高 mm</label><input v-model.number="form.net_height_mm" type="number" min="1" /></div>
          <div class="field"><label>板料宽 mm</label><input v-model.number="form.board_width_mm" type="number" min="1" /></div>
          <div class="field"><label>板料高 mm</label><input v-model.number="form.board_height_mm" type="number" min="1" /></div>
          <div class="field"><label>边条最小宽度 mm</label><input v-model.number="form.edge_min_mm" type="number" min="1" /></div>
        </div>
        <div class="alert info small">
          开口矩形与插座禁缝区在创建后的「墙面绘制」页中编辑；装饰缝宽度已在净尺寸中扣除，不再重复留缝。
        </div>
        <div class="row" style="justify-content:flex-end">
          <button class="btn" @click="showForm = false">取消</button>
          <button class="btn primary" :disabled="creating" @click="create">
            <span v-if="creating" class="spinner" />创建墙面
          </button>
        </div>
      </div>
    </div>

    <div class="grid g4" style="margin-bottom:16px" v-if="!loading">
      <div class="kpi">
        <div class="label">墙面</div>
        <div class="value">{{ walls.length }}<span class="unit">面</span></div>
      </div>
      <div class="kpi">
        <div class="label">在库整板</div>
        <div class="value">{{ boards.summary.available ?? 0 }}<span class="unit">张</span></div>
        <div class="tiny muted">已分配 {{ boards.summary.reserved ?? 0 }} · 已耗用 {{ boards.summary.consumed ?? 0 }}</div>
      </div>
      <div class="kpi">
        <div class="label">安装位置</div>
        <div class="value">{{ walls.reduce((s, w) => s + (w.progress?.positions || 0), 0) }}<span class="unit">处</span></div>
      </div>
      <div class="kpi">
        <div class="label">已签收</div>
        <div class="value">{{ walls.reduce((s, w) => s + (w.progress?.installed || 0), 0) }}<span class="unit">处</span></div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3 class="grow">墙面清单</h3><span class="tag outline">{{ walls.length }} 面</span></div>
      <div class="card-body tight">
        <div v-if="loading" class="empty"><span class="spinner" /> 加载中…</div>
        <div v-else-if="!walls.length" class="empty">还没有墙面。</div>
        <table v-else>
          <thead>
            <tr>
              <th style="width:110px">编号</th>
              <th>墙面 / 规格</th>
              <th style="width:130px">版本 / 状态</th>
              <th style="width:220px">排版</th>
              <th style="width:200px">安装进度</th>
              <th style="width:100px"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="w in walls" :key="w.id">
              <td class="mono">{{ w.code }}</td>
              <td>
                <div style="font-weight:600">{{ w.name }}<span class="muted"> · {{ w.project }}</span></div>
                <div class="tiny muted">
                  净 {{ fmt(w.net_width_mm) }}×{{ fmt(w.net_height_mm) }}mm · 纹理{{ GRAIN_LABELS[w.grain] }} ·
                  边条≥{{ w.edge_min_mm }}mm
                </div>
              </td>
              <td>
                <div class="row tight">
                  <span class="tag outline">v{{ w.version }}</span>
                  <span class="tag" :class="WALL_STATUS[w.status]?.cls">{{ WALL_STATUS[w.status]?.label }}</span>
                </div>
              </td>
              <td>
                <div class="tiny">{{ w.scheme_count }} 份排版</div>
                <div class="tiny muted">{{ w.approved_scheme || '未批准' }}</div>
              </td>
              <td>
                <div class="tiny" style="margin-bottom:4px">
                  签收 {{ w.progress.installed }}/{{ w.progress.positions }}
                  <span v-if="w.progress.missing" style="color:#b3261e"> · 缺 {{ w.progress.missing }}</span>
                  <span v-if="w.progress.surplus" class="muted"> · 余件 {{ w.progress.surplus }}</span>
                </div>
                <div class="progress-track">
                  <div class="progress-fill" :style="{ width: (w.progress.percent || 0) + '%' }" />
                </div>
              </td>
              <td style="text-align:right">
                <button class="btn sm" @click="open(w)">打开</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<style scoped>
.progress-track {
  height: 6px;
  border-radius: 4px;
  background: var(--line-2);
  overflow: hidden;
}
.progress-fill {
  height: 100%;
  background: var(--good);
  transition: width 0.3s;
}
</style>
