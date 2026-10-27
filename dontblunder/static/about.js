// The About page is static; this just fills in the header.
"use strict";

Account.load().then((acct) => acct.render(document.getElementById("account")));
