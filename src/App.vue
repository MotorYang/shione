<script setup lang="ts">
import Live2DViewer from "./components/Live2DViewer.vue";
</script>

<template>
  <Live2DViewer />
</template>

<style>
/* Reset global styles for transparency */
:root {
  font-family: Inter, Avenir, Helvetica, Arial, sans-serif;
/* 关键：使用 0.01 的透明度，肉眼看不见，但能让系统判定此处“有东西” */
  background-color: rgba(0, 0, 0, 0.01); 
  pointer-events: none;
  color: white;
  margin: 0;
  padding: 0;
  overflow: hidden; /* Prevent scrollbars */
}

body {
  margin: 0;
  padding: 0;
  background-color: transparent;
  width: 100vw;
  height: 100vh;
  overflow: hidden;
}

#app {
  width: 100%;
  height: 100%;
  background-color: transparent;
}
</style>
