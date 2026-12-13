<script setup lang="ts">
withDefaults(
  defineProps<{
    name: 'home' | 'chat' | 'chart' | 'calendar' | 'pulse' | 'user' | 'sun' | 'moon' | 'menu' | 'logout' | 'plus' | 'close' | 'shield' | 'grid' | 'list' | 'bell' | 'book' | 'check' | 'chevron-left' | 'chevron-right' | 'image' | 'trash' | 'edit' | 'arrow-right'
    size?: number
  }>(),
  { size: 16 },
)

const paths: Record<string, string> = {
  home: 'M4 11.5 12 5l8 6.5V20a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z',
  chat: 'M4 5h16v11H9l-5 4z',
  chart: 'M4 19V5m0 14h16M8 15l3-4 3 2 4-6',
  calendar: 'M5 7h14v13H5zM5 11h14M9 4v4M15 4v4',
  pulse: 'M3 12h4l2-5 3 10 2-5h6',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 3.6-6 8-6s8 2 8 6',
  sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M19 5l-1.5 1.5M6.5 17.5 5 19',
  moon: 'M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10z',
  menu: 'M4 7h16M4 12h16M4 17h16',
  logout: 'M14 5h5v14h-5M10 12H3m0 0 3-3m-3 3 3 3',
  plus: 'M12 5v14M5 12h14',
  close: 'M6 6l12 12M18 6 6 18',
  shield: 'M12 3l7 3v6c0 4.2-2.8 7.5-7 9-4.2-1.5-7-4.8-7-9V6zM9 12l2 2 4-4',
  grid: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.5M4 12h.5M4 18h.5',
  bell: 'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4',
  book: 'M5 4h9a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM17 7a3 3 0 0 1 3 3v10H9',
  check: 'M5 12l4 4 10-10',
  'chevron-left': 'M15 6l-6 6 6 6',
  'chevron-right': 'M9 6l6 6-6 6',
  image: 'M4 5h16v14H4zM4 16l4-4 3 3 5-5 4 4M9 9.5a1 1 0 1 0 0-2 1 1 0 0 0 0 2',
  trash: 'M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13M10 11v6M14 11v6',
  edit: 'M4 20h4l10-10-4-4L4 16zM14 6l4 4',
  'arrow-right': 'M4 12h16m0 0-6-6m6 6-6 6',
}
</script>

<template>
  <svg
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="1.5"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
  >
    <path :d="paths[name]" />
  </svg>
</template>
