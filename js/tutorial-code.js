// Rouge marks most C, C++ and Java identifiers as plain names. Reclassify them
// by context so calls, constants and types get their own colour.
(function () {
  var types = /^(uint|int|size|ssize|pid|uid|status|binder|kuid|ktime)\w*_t$|^[A-Z][A-Za-z0-9]*[a-z][A-Za-z0-9]*$/;
  document.querySelectorAll('.tutorial-body .rouge-code span').forEach(function (el) {
    if (!/^(n|na|nc|nl|kr|nb)$/.test(el.className)) return;
    var name = el.textContent;
    var next = el.nextSibling;
    var call = next && next.nodeType === 1 && next.textContent.charAt(0) === '(';
    if (/^[A-Z][A-Z0-9_]{2,}$/.test(name)) el.className = 'no';
    else if (call) el.className = 'nf';
    else if (types.test(name)) el.className = 'nc';
    else el.className = 'n';
  });
})();
