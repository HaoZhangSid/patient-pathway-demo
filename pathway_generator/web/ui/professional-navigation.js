"use strict";

/* 三个专业页面共用普通展开导航。无脚本时保留原链接，不改业务状态或重建节点。 */
(() => {
  const sidebar=document.querySelector(".professional-sidebar");
  const toggle=sidebar?.querySelector(".professional-menu-toggle");
  const navigation=toggle && document.getElementById(toggle.getAttribute("aria-controls"));
  if(!sidebar || !toggle || !navigation || sidebar.dataset.navigationReady === "true" || !window.matchMedia)return;
  sidebar.dataset.navigationReady="true";
  const compact=window.matchMedia("(max-width: 48rem)");
  let expanded=false;
  function update() {
    const focused=document.activeElement;
    if(compact.matches && navigation.contains(focused))expanded=true;
    navigation.hidden=compact.matches && !expanded;
    toggle.hidden=!compact.matches;
    toggle.setAttribute("aria-expanded",String(!navigation.hidden));
    if(!compact.matches && focused === toggle) {
      (navigation.querySelector('[aria-current="page"]') || navigation.querySelector("a"))?.focus({preventScroll:true});
    }
  }
  toggle.addEventListener("click",()=>{expanded=!expanded;navigation.hidden=!expanded;toggle.setAttribute("aria-expanded",String(expanded));});
  sidebar.addEventListener("keydown",(event)=>{
    if(event.key !== "Escape" || !compact.matches || navigation.hidden
      || !(navigation.contains(event.target) || event.target === toggle))return;
    event.preventDefault();expanded=false;navigation.hidden=true;toggle.setAttribute("aria-expanded","false");toggle.focus({preventScroll:true});
  });
  if(compact.addEventListener)compact.addEventListener("change",update);
  else compact.addListener?.(update);
  update();
})();
