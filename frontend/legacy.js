/* Boots the SocialX shell (navy navigation) on pages that still use dashboard.js. */
(function () {
    const NAV_FOR_PAGE = {
        tickets: "inbox", customers: "inbox", monitoring: "listening",
    };
    document.addEventListener("DOMContentLoaded", () => {
        SX.boot({ nav: NAV_FOR_PAGE[document.body.dataset.page] || "inbox" });
    });
})();
