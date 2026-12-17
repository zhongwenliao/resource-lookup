import Vue from 'vue';
import Router from 'vue-router';

Vue.use(Router);

// 单页应用：华源湘条码追溯系统 —— 码对绑定（含出货直绑）+ 溯源查询
// （hash 模式，兼容 Electron file:// 协议）
// 标签生成 / 扫码绑定已下线：根路由重定向到码对绑定，避免旧快捷方式/历史链接落空
export default new Router({
  routes: [{
    path: '/',
    redirect: '/pair'
  }, {
    path: '/pair',
    name: 'PairBind',
    component: () => import(/* webpackChunkName: "pairbind" */ '@/views/PairBind.vue'),
    meta: { name: '码对绑定' }
  }, {
    path: '/lookup',
    name: 'QrLookup',
    component: () => import(/* webpackChunkName: "qrlookup" */ '@/views/QrLookup.vue'),
    meta: { name: '二维码溯源查询' }
  }]
});
