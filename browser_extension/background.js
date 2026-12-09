chrome.action.onClicked.addListener((tab) => {
  chrome.sidePanel.open({ windowId: tab.windowId }).catch(console.error);
  // A panel already open in this window may need to refresh its temporary grant.
  chrome.runtime.sendMessage({ type: "capture:action", windowId: tab.windowId }).catch(() => {});
});
