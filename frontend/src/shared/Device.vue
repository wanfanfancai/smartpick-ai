<script setup lang="ts">
defineProps({ tone: String, face: Boolean });
</script>
<template>
  <div class="device" :class="[tone, { face }]">
    <template v-if="!face">
      <div class="island"><i v-for="i in 3" :key="i"></i><em></em></div>
      <div class="back"></div>
      <svg class="apple" viewBox="0 0 50 60">
        <path
          fill="currentColor"
          d="M26 14Q26 3 38 1Q37 12 26 14M25 18C16 15 11 12 5 20C-4 31 8 55 15 57C19 59 21 55 26 55C31 55 34 59 38 56Q44 50 47 42C35 36 37 25 45 21C39 13 32 15 25 18"
        /></svg
    ></template>
    <template v-else
      ><div class="wall"></div>
      <div class="notch"></div
    ></template>
  </div>
</template>
<style>
.device {
  position: relative;
  aspect-ratio: 0.485;
  height: 100%;
  border-radius: 16% / 8%;
  background:
    linear-gradient(118deg, #ffffff88, transparent 32%, #0001 85%), var(--c);
  box-shadow:
    inset 2px 1px 2px #fff9,
    inset -2px -1px 2px #0003,
    0 0 0 1px var(--rim),
    -3px 1px 0 var(--rim),
    -5px 2px 4px #14233c25,
    0 12px 15px -7px #10234532;
  color: var(--rim);
  flex: none;
  isolation: isolate;
}
.orange {
  --c: #f88744;
  --rim: #b94f1b;
}
.purple {
  --c: #d3cce8;
  --rim: #948eac;
}
.blue {
  --c: #d7ebfa;
  --rim: #8aaac5;
}
.navy {
  --c: #414b67;
  --rim: #202736;
}
.indigo {
  --c: #94a6ff;
  --rim: #4c60be;
}
.white {
  --c: #f9f8f4;
  --rim: #bdbdbb;
}
.island {
  position: absolute;
  top: 3%;
  left: 6%;
  width: 34%;
  height: 29%;
  border-radius: 50% / 29%;
  box-shadow:
    inset 1px 1px 2px #fffb,
    1px 2px 3px #0004;
  background: linear-gradient(125deg, #ffffff55, #0002), var(--c);
}
.island i {
  position: absolute;
  display: block;
  width: 78%;
  aspect-ratio: 1;
  top: 5%;
  left: 11%;
  border-radius: 50%;
  background:
    radial-gradient(circle at 59% 32%, #6871ad 0%, #272945 5%, transparent 12%),
    radial-gradient(
      circle at 40% 57%,
      #353754,
      #090a15 14%,
      #0f0f1b 35%,
      #2a3043 40%,
      #0a0a0e 48%,
      #111218 59%,
      #777 61%,
      #222 65%,
      #fff8 68%,
      var(--c) 71%
    );
  box-shadow:
    1px 1px 2px #0007,
    -1px -1px 1px #fff8;
}
.island i:nth-child(2) {
  top: auto;
  bottom: 5%;
}
.island i:nth-child(3) {
  display: none;
}
.island em {
  position: absolute;
  top: 32%;
  left: 116%;
  border-radius: 50%;
  width: 33%;
  aspect-ratio: 1;
  background: #fff9e9;
  box-shadow: 0 0 2px #0005;
}
.orange .island,
.navy .island,
.blue .island {
  width: 90%;
  left: 5%;
  border-radius: 16% / 25%;
}
.orange .island i,
.navy .island i,
.blue .island i {
  width: 29%;
  left: 5%;
}
:is(.orange, .navy) .island i:nth-child(3) {
  display: block;
  top: 28%;
  left: 35%;
}
:is(.orange, .navy, .blue) .island em {
  left: 78%;
  width: 13%;
  top: 15%;
}
:is(.orange, .navy) .island:after {
  content: "";
  position: absolute;
  width: 12%;
  left: 79%;
  bottom: 14%;
  aspect-ratio: 1;
  border-radius: 50%;
  background: #252128;
}
:is(.orange, .navy) .back {
  position: absolute;
  inset: 34% 5% 3%;
  border-radius: 15% / 12%;
  background: #ffffff15;
  box-shadow: 0 0 1px #0004;
}
:is(.blue, .white) .island i:nth-child(2) {
  display: none;
}
.blue .island {
  height: 17%;
}
.blue .island i {
  top: 12%;
}
.blue .island em {
  top: 35%;
}
.white .island {
  height: 16%;
}
.apple {
  position: absolute;
  width: 22%;
  left: 39%;
  top: 45%;
  opacity: 0.78;
}
.device.face {
  background: #0a0b11;
  overflow: hidden;
}
.wall {
  position: absolute;
  inset: 2% 4%;
  border-radius: 14% / 7%;
  background:
    radial-gradient(
      ellipse 96% 42% at 18% 49%,
      transparent 59%,
      #f0faff 60%,
      #91bfff 63%,
      #334fff 80%,
      transparent 94%
    ),
    radial-gradient(
      ellipse 86% 45% at 94% 34%,
      #0c174a 10%,
      #2d56ca 53%,
      #d6eeff 60%,
      #7896fd 63%,
      transparent 83%
    ),
    linear-gradient(
      130deg,
      #d2ecff,
      #3461fc 28%,
      #091442 68%,
      #456bff 89%,
      #d7f2ff
    );
}
.notch {
  position: absolute;
  top: 3.8%;
  width: 30%;
  height: 4%;
  left: 35%;
  background: #08090a;
  border-radius: 20px;
}
</style>
