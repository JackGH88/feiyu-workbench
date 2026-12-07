/* 两份协议的唯一正文来源；正式登录与静态预览共用。 */
(() => {
  "use strict";
  const documents = {
    terms: {title: "开源许可", version: "MIT", body: '<p>飞鱼工作台采用 MIT 许可证。完整授权条件见项目根目录 LICENSE。</p>'},
    privacy: {title: "本机数据与第三方服务", version: "飞鱼工作台", body: '<p>工作区数据保存在本机。服务密钥通过系统凭据库保存。使用模型或平台接口时，相关请求会发送到所选服务商。</p>'}
  };
  let dialog;
  let trigger;
  function close() {
    if (dialog?.open) dialog.close();
  }
  function open(kind, source) {
    const doc = documents[kind];
    if (!doc) return;
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.id = "legalDocumentModal";
      dialog.setAttribute("aria-labelledby", "legalDocumentTitle");
      document.body.append(dialog);
      dialog.addEventListener("cancel", event => { event.preventDefault(); close(); });
      dialog.addEventListener("close", () => { if (trigger?.isConnected) trigger.focus(); });
      dialog.addEventListener("click", event => { if (event.target.closest("[data-legal-close]")) close(); });
    }
    trigger = source;
    dialog.innerHTML = `<header class="legal-document-head"><div><h2 id="legalDocumentTitle">${doc.title}</h2><p>${doc.version}</p></div><button class="am-modal-dismiss" type="button" data-legal-close aria-label="关闭${doc.title}" autofocus><svg class="am-modal-close-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6 6 18"/></svg></button></header><article class="legal-document-body" tabindex="0" aria-label="${doc.title}正文">${doc.body}</article>`;
    dialog.showModal();
    dialog.querySelector("[data-legal-close]").focus();
    dialog.querySelector("article").scrollTop = 0;
  }
  document.addEventListener("click", event => {
    const source = event.target.closest("[data-legal-document]");
    if (!source) return;
    event.preventDefault();
    event.stopPropagation();
    open(source.dataset.legalDocument, source);
  }, true);
  // Isolate the child dialog from the account dialog's document-level Esc/Tab handlers.
  document.addEventListener("keydown", event => {
    if (!dialog?.open || !["Escape", "Tab"].includes(event.key)) return;
    event.stopImmediatePropagation();
    if (event.key === "Escape") { event.preventDefault(); close(); return; }
    const controls = [...dialog.querySelectorAll("button, [tabindex='0']")];
    const index = controls.indexOf(document.activeElement);
    if (index < 0 || (event.shiftKey ? index === 0 : index === controls.length - 1)) {
      event.preventDefault();
      controls[event.shiftKey ? controls.length - 1 : 0].focus();
    }
  }, true);
})();
