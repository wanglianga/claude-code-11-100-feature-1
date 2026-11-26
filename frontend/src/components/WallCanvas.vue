<script setup>
import { computed, ref } from 'vue'
import { PANEL_STATUS } from '../lib/api'

// 墙面 SVG 画布：按毫米 1:1 坐标渲染净墙、板列几何片、开口、插座禁缝区与缝线。
// 设计模式下开口的四条边与整体均可拖动，松手时把新边界提交给父组件重算。
const props = defineProps({
  wall: { type: Object, required: true },
  panels: { type: Array, default: () => [] }, // 计算排版或已批准面板的矩形几何片
  seams: { type: Array, default: () => [] },
  badSeams: { type: Array, default: () => [] },
  openings: { type: Array, default: () => [] },
  socketZones: { type: Array, default: () => [] },
  editable: { type: Boolean, default: false },
  selectedCol: { type: Number, default: -1 },
  statusByCol: { type: Object, default: null }, // col_index -> 面板状态（交付视图）
})
const emit = defineEmits(['select-panel', 'drag-opening'])

const W = computed(() => props.wall.net_width_mm)
const H = computed(() => props.wall.net_height_mm)
const viewBox = computed(() => `-140 -170 ${W.value + 260} ${H.value + 330}`)

const badSeamSet = computed(() => new Set(props.badSeams))

const PIECE_FILL = '#bcd4f6'
const PIECE_FILL_SEL = '#7fb0f0'
const STATUS_FILLS = {
  pending: '#d7dee8',
  cut: '#bcd4f6',
  issued: '#f5d9a8',
  installed: '#a9e2c5',
  surplus: '#e3e5e9',
  missing: '#f2b8b5',
}

function pieceFill(panel) {
  if (props.statusByCol) {
    const st = props.statusByCol[panel.col_index]
    return STATUS_FILLS[st] || PIECE_FILL
  }
  return panel.col_index === props.selectedCol ? PIECE_FILL_SEL : PIECE_FILL
}

// ---------------------------------------------------------------- 拖动孔边
const svgEl = ref(null)
const drag = ref(null) // {id, edge, rect:{x,y,w,h}}

function toMm(evt) {
  const pt = new DOMPoint(evt.clientX, evt.clientY)
  return pt.matrixTransform(svgEl.value.getScreenCTM().inverse())
}

const liveOpenings = computed(() => {
  if (!drag.value) return props.openings
  return props.openings.map((o) => (o.id === drag.value.id ? { ...o, ...drag.value.rect } : o))
})

function startDrag(evt, opening, edge) {
  if (!props.editable) return
  evt.stopPropagation()
  evt.target.setPointerCapture(evt.pointerId)
  drag.value = { id: opening.id, edge, rect: { x: opening.x, y: opening.y, w: opening.w, h: opening.h } }
}

function onDrag(evt) {
  if (!drag.value) return
  const p = toMm(evt)
  const r = { ...drag.value.rect }
  const MIN = 50
  if (drag.value.edge === 'move') {
    if (drag.value.anchor === undefined) {
      drag.value.anchor = { dx: p.x - r.x, dy: p.y - r.y }
    }
    r.x = Math.round(Math.min(Math.max(p.x - drag.value.anchor.dx, 0), W.value - r.w))
    r.y = Math.round(Math.min(Math.max(p.y - drag.value.anchor.dy, 0), H.value - r.h))
  } else {
    if (drag.value.edge === 'l') {
      const nx = Math.round(Math.min(Math.max(p.x, 0), r.x + r.w - MIN))
      r.w += r.x - nx
      r.x = nx
    }
    if (drag.value.edge === 'r') r.w = Math.round(Math.min(Math.max(p.x, r.x + MIN), W.value) - r.x)
    if (drag.value.edge === 't') {
      const ny = Math.round(Math.min(Math.max(p.y, 0), r.y + r.h - MIN))
      r.h += r.y - ny
      r.y = ny
    }
    if (drag.value.edge === 'b') r.h = Math.round(Math.min(Math.max(p.y, r.y + MIN), H.value) - r.y)
  }
  drag.value.rect = r
}

function endDrag() {
  if (!drag.value) return
  const { id, rect } = drag.value
  const orig = props.openings.find((o) => o.id === id)
  drag.value = null
  if (orig && (orig.x !== rect.x || orig.y !== rect.y || orig.w !== rect.w || orig.h !== rect.h)) {
    emit('drag-opening', id, rect)
  }
}

const HANDLE = 90 // 手柄边长（mm）
</script>

<template>
  <div class="canvas-wrap" @pointermove="onDrag" @pointerup="endDrag">
    <svg ref="svgEl" :viewBox="viewBox" class="wall-svg" @pointerleave="endDrag">
      <!-- 墙面 -->
      <rect x="0" y="0" :width="W" :height="H" fill="#fbfcfe" stroke="#39414f" stroke-width="6" />

      <!-- 插座禁缝区 -->
      <g v-for="z in socketZones" :key="z.id">
        <rect :x="z.x" y="0" :width="z.width" :height="H" fill="rgba(196,65,12,0.13)"
              stroke="#c2410c" stroke-width="3" stroke-dasharray="24 14" />
        <text :x="z.x + z.width / 2" y="-110" text-anchor="middle" class="zone-label">
          禁缝 {{ z.x }}–{{ z.x + z.width }}
        </text>
      </g>

      <!-- 板片几何（矩形集合） -->
      <g v-for="p in panels" :key="p.col_index" @click="emit('select-panel', p)" class="panel-g">
        <rect v-for="(pc, i) in p.pieces" :key="i" :x="pc.x" :y="pc.y" :width="pc.w" :height="pc.h"
              :fill="pieceFill(p)" :stroke="p.col_index === selectedCol ? '#1f5fbf' : '#5b7ba6'"
              :stroke-width="p.col_index === selectedCol ? 10 : 4" />
        <rect :x="p.x" :y="p.y" :width="p.w" :height="p.h" fill="none"
              stroke="#8fa3bd" stroke-width="2" stroke-dasharray="30 16" />
        <text v-if="p.needs_site_confirm" :x="p.x + 60" :y="p.y + 150" class="confirm-mark">⚠</text>
        <text :x="p.x + p.w / 2" :y="H + 130" text-anchor="middle" class="dim-label">
          {{ p.w }}
        </text>
        <text :x="p.x + p.w / 2" :y="H + 260" text-anchor="middle" class="dim-sub">
          第{{ p.col_index + 1 }}列
        </text>
      </g>

      <!-- 缝线 -->
      <g v-for="s in seams" :key="'seam' + s">
        <line :x1="s" y1="0" :x2="s" :y2="H"
              :stroke="badSeamSet.has(s) ? '#b3261e' : '#98a4b8'" stroke-width="5"
              :stroke-dasharray="badSeamSet.has(s) ? 'none' : '40 24'" />
        <text :x="s" y="-40" text-anchor="middle" :class="badSeamSet.has(s) ? 'seam-bad' : 'seam-label'">
          缝 {{ s }}
        </text>
      </g>

      <!-- 开口（可拖动孔边） -->
      <g v-for="o in liveOpenings" :key="o.id">
        <rect :x="o.x" :y="o.y" :width="o.w" :height="o.h" fill="rgba(16,20,27,0.10)"
              stroke="#39414f" stroke-width="4" stroke-dasharray="28 16" />
        <text :x="o.x + o.w / 2" :y="o.y + o.h / 2" text-anchor="middle" class="opening-label">
          {{ o.label || o.id }} {{ o.w }}×{{ o.h }}
        </text>
        <template v-if="editable">
          <rect :x="o.x - HANDLE / 2" :y="o.y + o.h / 2 - HANDLE / 2" :width="HANDLE" :height="HANDLE"
                class="handle" style="cursor: ew-resize" @pointerdown="startDrag($event, o, 'l')" />
          <rect :x="o.x + o.w - HANDLE / 2" :y="o.y + o.h / 2 - HANDLE / 2" :width="HANDLE" :height="HANDLE"
                class="handle" style="cursor: ew-resize" @pointerdown="startDrag($event, o, 'r')" />
          <rect :x="o.x + o.w / 2 - HANDLE / 2" :y="o.y - HANDLE / 2" :width="HANDLE" :height="HANDLE"
                class="handle" style="cursor: ns-resize" @pointerdown="startDrag($event, o, 't')" />
          <rect :x="o.x + o.w / 2 - HANDLE / 2" :y="o.y + o.h - HANDLE / 2" :width="HANDLE" :height="HANDLE"
                class="handle" style="cursor: ns-resize" @pointerdown="startDrag($event, o, 'b')" />
          <circle :cx="o.x + o.w / 2" :cy="o.y + o.h / 2" :r="HANDLE / 2"
                  class="handle move" style="cursor: move" @pointerdown="startDrag($event, o, 'move')" />
        </template>
      </g>

      <!-- 尺寸标注 -->
      <text :x="W / 2" :y="H + 380" text-anchor="middle" class="dim-title">
        净宽 {{ W }}mm × 净高 {{ H }}mm（装饰缝已扣除，按净覆盖计算）
      </text>
    </svg>
    <div class="legend tiny muted">
      <span><i class="sw" :style="{ background: PIECE_FILL }" />板片几何</span>
      <span><i class="sw" style="background: rgba(16,20,27,0.10); border: 1px dashed #39414f" />开口（不计面积）</span>
      <span><i class="sw" style="background: rgba(196,65,12,0.2)" />插座禁缝区</span>
      <span><i class="sw" style="background: #98a4b8; height: 2px" />缝线</span>
      <span v-if="statusByCol" v-for="(v, k) in PANEL_STATUS" :key="k">
        <i class="sw" :style="{ background: STATUS_FILLS[k] }" />{{ v.label }}
      </span>
      <span v-if="editable">拖动开口边缘手柄可改孔边界，松手后按实际几何重算</span>
    </div>
  </div>
</template>

<style scoped>
.canvas-wrap {
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: #eef1f5;
  overflow: hidden;
}
.wall-svg {
  display: block;
  width: 100%;
  max-height: 560px;
  touch-action: none;
  user-select: none;
}
.panel-g {
  cursor: pointer;
}
.dim-label {
  font-size: 95px;
  fill: #414a58;
  font-family: var(--mono);
}
.dim-sub {
  font-size: 80px;
  fill: #6c7787;
}
.dim-title {
  font-size: 92px;
  fill: #414a58;
}
.seam-label {
  font-size: 80px;
  fill: #6c7787;
  font-family: var(--mono);
}
.seam-bad {
  font-size: 88px;
  fill: #b3261e;
  font-weight: 700;
  font-family: var(--mono);
}
.zone-label {
  font-size: 84px;
  fill: #c2410c;
  font-weight: 600;
}
.opening-label {
  font-size: 88px;
  fill: #39414f;
  font-weight: 600;
}
.confirm-mark {
  font-size: 190px;
  fill: #a45b00;
}
.handle {
  fill: #fff;
  stroke: #1f5fbf;
  stroke-width: 8;
}
.handle.move {
  fill: #1f5fbf;
  opacity: 0.85;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  padding: 8px 12px;
  align-items: center;
}
.legend .sw {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 3px;
  margin-right: 4px;
  vertical-align: -1px;
}
</style>
