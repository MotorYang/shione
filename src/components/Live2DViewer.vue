<script setup lang="ts">
import { onMounted, ref, onBeforeUnmount } from 'vue'
import * as PIXI from 'pixi.js'
import { Live2DModel } from 'pixi-live2d-display/cubism4'
import { getCurrentWindow } from '@tauri-apps/api/window'

(window as any).PIXI = PIXI
const appWindow = getCurrentWindow()

const canvasRef = ref<HTMLCanvasElement | null>(null)
const isHit = ref(false)

let app: PIXI.Application | null = null
let model: Live2DModel | null = null

onMounted(async () => {
  if (!canvasRef.value) return
  const dpr = window.devicePixelRatio || 1

  app = new PIXI.Application({
    view: canvasRef.value,
    backgroundAlpha: 0,
    resizeTo: window,
    resolution: dpr,
    autoDensity: true,
    antialias: true
  })

  try {
    model = await Live2DModel.from('/models/hiyori/hiyori_free_t08.model3.json')
    app.stage.addChild(model as any)

const fitModel = () => {
  if (!app || !model) return
  
  const scale = app.screen.height / model.height
  
  model.anchor.set(0.5, 0.5)
  model.scale.set(scale)
  model.x = app.screen.width / 2
  model.y = app.screen.height / 2
}
    fitModel()
    window.addEventListener('resize', fitModel)

    // 精准碰撞检测
    app.ticker.add(() => {
      if (!model || !app) return
      const mousePos = app.renderer.plugins.interaction.mouse.global
      
      // 获取所有命中区域
      const hitAreas = model.hitTest(mousePos.x, mousePos.y)

      console.log('命中区域:', hitAreas)
      
      // 过滤掉范围过大的无效区域（如：Global, Canvas, Root 等）
      // 只保留核心身体部位
      const targetParts = ['body']
      const isTargetHit = hitAreas.some(name => 
        targetParts.some(p => name.toLowerCase().includes(p))
      )

      isHit.value = isTargetHit
    })

    canvasRef.value.addEventListener('mousedown', async (e) => {
      if (isHit.value && e.button === 0) {
        await appWindow.startDragging()
      }
    })

    model.on('pointertap', () => {
      if (model) (model as any).motion('Tap')
    })

  } catch (err) {
    console.error("Live2D 加载失败:", err)
  }
})

onBeforeUnmount(() => {
  if (app) app.destroy(true, { children: true })
})
</script>

<template>
  <div class="main-container">
    <canvas
      ref="canvasRef"
      class="live2d-canvas"
      :style="{
        /* 核心技巧：
          当鼠标没碰到人物时，pointer-events 为 none，鼠标直接穿透到桌面。
          当鼠标碰到人物时，变回 auto，此时点击和 mousedown 事件生效。
        */
        pointerEvents: 'none'
      }"
    />
    <div class="drag-bar" data-tauri-drag-region></div>
  </div>
</template>

<style scoped>
.main-container {
  position: fixed;
  inset: 0;
  width: 100vw;
  height: 100vh;
  margin: 0;
  padding: 0;
  /* 容器本身必须是不拦截鼠标的 */
  pointer-events: none;
  overflow: hidden;
}

.live2d-canvas {
  width: 100%;
  height: 100%;
  display: block;
  position: relative;
  z-index: 10;
  /* 即使在 none 状态下，PIXI 的 ticker 依然能监听到鼠标在窗口内的坐标 */
}

.drag-bar {
  position: absolute;
  bottom: -25px;
  left: 50%;
  /* 使用 3D 变换制作透视效果 */
  transform: translateX(-50%) perspective(500px) rotateX(65deg);
  width: 100px;
  height: 100px;
  /* 径向渐变模拟光效 */
  background: radial-gradient(circle, rgba(255, 255, 255, 0.15) 0%, rgba(255, 255, 255, 0.02) 60%, transparent 100%);
  border-radius: 50%;
  /* 始终允许点击这个条来挪动窗口 */
  pointer-events: auto;
  z-index: 1;
  cursor: grab;
  /* 科技感边框 */
  border: 2px solid rgba(255, 255, 255, 0.15);
  box-shadow: 
    0 0 20px rgba(255, 255, 255, 0.1),
    inset 0 0 30px rgba(255, 255, 255, 0.05);
  backdrop-filter: blur(2px);
}

/* 调试用：如果想看碰撞范围，可以临时开启 */
/* .live2d-canvas { background: v-bind(isHit ? 'rgba(0,255,0,0.1)' : 'transparent'); } */
</style>
