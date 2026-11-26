<script setup>
import { computed } from 'vue'
import { fmt, fmtArea, mm, PANEL_STATUS } from '../lib/api'

// 板片下钻：一块物理板的裁件图（来源板 + 修宽条 + 洞口裁块）、矩形几何片、
// 面积守恒与状态。一块物理板可能含多个几何片，但标签只有一张（panel.code）。
const props = defineProps({
  panel: { type: Object, required: true },
  wall: { type: Object, required: true },
})
const emit = defineEmits(['close'])

const BW = computed(() => props.wall.board_width_mm)
const BH = computed(() => props.wall.board_height_mm)

const trimStrip = computed(() => (props.panel.leftovers || []).find((l) => l.kind === 'trim_strip'))
const cutouts = computed(() => (props.panel.leftovers || []).filter((l) => l.kind === 'opening_cutout'))

const conservation = computed(() => {
  const panelArea = props.panel.w * props.panel.h
  const loArea = (props.panel.leftovers || []).reduce((s, l) => s + l.w * l.h, 0)
  const board = BW.value * BH.value
  return {
    panelArea,
    loArea,
    board,
    balanced: panelArea + loArea === board,
  }
})

const statusMeta = computed(() => PANEL_STATUS[props.panel.status] || null)
</script>

<template>
  <div class="drawer-mask" @click.self="emit('close')">
    <div class="drawer">
      <div class="drawer-head">
        <div class="grow">
          <h3>
            第 {{ panel.col_index + 1 }} 列安装板
            <span v-if="panel.code" class="mono muted small">{{ panel.code }}</span>
          </h3>
          <div class="muted small">
            墙面位置 x={{ fmt(panel.x) }}mm · 净尺寸 {{ fmt(panel.w) }}×{{ fmt(panel.h) }}mm
            <template v-if="panel.measured_width_mm">
              · 实测 {{ fmt(panel.measured_width_mm) }}×{{ fmt(panel.measured_height_mm) }}mm（真实尺寸）
            </template>
          </div>
        </div>
        <span v-if="statusMeta" class="tag" :class="statusMeta.cls">{{ statusMeta.label }}</span>
        <span v-if="panel.needs_site_confirm" class="tag amber">需现场确认</span>
        <button class="btn ghost sm" @click="emit('close')">关闭</button>
      </div>

      <div class="drawer-body">
        <div class="grid2">
          <div>
            <h4>裁件图（来源板 {{ panel.board_tag || '待分配' }} {{ BW }}×{{ BH }}）</h4>
            <svg :viewBox="`-90 -110 ${BW + 180} ${BH + 240}`" class="cut-svg">
              <rect x="0" y="0" :width="BW" :height="BH" fill="#f4f6f9" stroke="#39414f" stroke-width="5" />
              <!-- 面板区域 -->
              <rect x="0" y="0" :width="panel.w" :height="panel.h" fill="#bcd4f6" stroke="#1f5fbf" stroke-width="4" />
              <!-- 修宽剩料条 -->
              <rect v-if="trimStrip" :x="trimStrip.x" :y="trimStrip.y" :width="trimStrip.w" :height="trimStrip.h"
                    fill="#dde1e7" stroke="#8d99ad" stroke-width="3" stroke-dasharray="20 12" />
              <!-- 洞口裁块 -->
              <rect v-for="(c, i) in cutouts" :key="i" :x="c.x" :y="c.y" :width="c.w" :height="c.h"
                    fill="rgba(16,20,27,0.14)" stroke="#b3261e" stroke-width="3" stroke-dasharray="18 10" />
              <text :x="panel.w / 2" :y="panel.h / 2" text-anchor="middle" class="cut-label">
                板片 {{ fmt(panel.w) }}×{{ fmt(panel.h) }}
              </text>
              <text v-if="trimStrip" :x="trimStrip.x + trimStrip.w / 2" :y="BH / 2" text-anchor="middle" class="cut-sub">
                剩料 {{ fmt(trimStrip.w) }}×{{ fmt(trimStrip.h) }}
              </text>
              <text v-for="(c, i) in cutouts" :key="'t' + i" :x="c.x + c.w / 2" :y="c.y + c.h / 2"
                    text-anchor="middle" class="cut-hole">
                裁块 {{ fmt(c.w) }}×{{ fmt(c.h) }}
              </text>
              <text :x="BW / 2" :y="BH + 130" text-anchor="middle" class="cut-sub">
                来源板 {{ BW }}×{{ BH }}mm · 纹理{{ wall.grain === 'none' ? '无' : wall.grain === 'vertical' ? '竖向' : '横向' }}（禁止旋转）
              </text>
            </svg>
            <div class="tiny muted" style="margin-top:6px">
              面积守恒：板片 {{ fmtArea(conservation.panelArea) }} + 剩料 {{ fmtArea(conservation.loArea) }}
              = 整板 {{ fmtArea(conservation.board) }}
              <span :class="conservation.balanced ? 'ok' : 'bad'">
                {{ conservation.balanced ? '✓ 平衡' : '✗ 不平衡' }}
              </span>
            </div>
          </div>

          <div>
            <h4>矩形几何片（{{ (panel.pieces || []).length }} 片 / 1 块物理板）</h4>
            <table class="tbl">
              <thead>
                <tr><th>#</th><th>位置 x,y</th><th>尺寸</th><th class="r">面积</th></tr>
              </thead>
              <tbody>
                <tr v-for="(pc, i) in panel.pieces" :key="i">
                  <td class="num">{{ i + 1 }}</td>
                  <td class="num">{{ fmt(pc.x) }}, {{ fmt(pc.y) }}</td>
                  <td class="num">{{ fmt(pc.w) }}×{{ fmt(pc.h) }}</td>
                  <td class="num r">{{ fmtArea(pc.w * pc.h) }}</td>
                </tr>
              </tbody>
              <tfoot>
                <tr>
                  <td colspan="3" class="r"><b>净覆盖（洞口空白不计入）</b></td>
                  <td class="num r"><b>{{ fmtArea(panel.net_area_mm2) }}</b></td>
                </tr>
              </tfoot>
            </table>

            <h4 style="margin-top:14px">剩料尺寸</h4>
            <table class="tbl" v-if="(panel.leftovers || []).length">
              <thead>
                <tr><th>类型</th><th>尺寸</th><th class="r">面积</th></tr>
              </thead>
              <tbody>
                <tr v-for="(l, i) in panel.leftovers" :key="i">
                  <td>{{ l.kind === 'trim_strip' ? '修宽条' : '洞口裁块' }}</td>
                  <td class="num">{{ fmt(l.w) }}×{{ fmt(l.h) }}</td>
                  <td class="num r">{{ fmtArea(l.w * l.h) }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="muted small">整板利用，无剩料。</p>

            <template v-if="panel.hole_ids && panel.hole_ids.length">
              <h4 style="margin-top:14px">涉及开口</h4>
              <p class="small">
                <span v-for="hid in panel.hole_ids" :key="hid" class="tag outline" style="margin-right:6px">{{ hid }}</span>
                <span class="muted">开口只在其所属板内求差，不在整墙上重复扣除</span>
              </p>
            </template>

            <template v-if="panel.cut_at || panel.issued_at || panel.installed_at">
              <h4 style="margin-top:14px">流转</h4>
              <ul class="timeline small">
                <li v-if="panel.cut_at">裁切完成：{{ new Date(panel.cut_at).toLocaleString('zh-CN') }}</li>
                <li v-if="panel.issued_at">仓库出件：{{ new Date(panel.issued_at).toLocaleString('zh-CN') }}</li>
                <li v-if="panel.installed_at">现场签收：{{ new Date(panel.installed_at).toLocaleString('zh-CN') }}</li>
              </ul>
            </template>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.drawer-mask {
  position: fixed;
  inset: 0;
  background: rgba(16, 20, 27, 0.42);
  z-index: 60;
  display: flex;
  justify-content: flex-end;
}
.drawer {
  width: min(860px, 94vw);
  height: 100%;
  background: var(--panel);
  box-shadow: -12px 0 40px rgba(16, 24, 40, 0.25);
  display: flex;
  flex-direction: column;
}
.drawer-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line-2);
}
.drawer-head .grow {
  flex: 1;
}
.drawer-body {
  padding: 16px 18px 40px;
  overflow-y: auto;
}
.grid2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 18px;
}
.cut-svg {
  width: 100%;
  max-height: 420px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #eef1f5;
}
.cut-label {
  font-size: 100px;
  fill: #1f5fbf;
  font-weight: 600;
}
.cut-sub {
  font-size: 84px;
  fill: #6c7787;
}
.cut-hole {
  font-size: 84px;
  fill: #b3261e;
}
.ok {
  color: var(--good);
  font-weight: 600;
}
.bad {
  color: var(--bad);
  font-weight: 600;
}
.tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}
.tbl th,
.tbl td {
  padding: 5px 8px;
  border-bottom: 1px solid var(--line-2);
  text-align: left;
}
.tbl .r {
  text-align: right;
}
.timeline {
  margin: 0;
  padding-left: 18px;
  color: var(--ink-2);
}
@media (max-width: 900px) {
  .grid2 {
    grid-template-columns: 1fr;
  }
}
</style>
