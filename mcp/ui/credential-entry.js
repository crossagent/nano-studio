async function encryptCredential(challenge, bytes) {
  const encode = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer)));
  const spki = Uint8Array.from(atob(challenge.publicKey), ch => ch.charCodeAt(0));
  const publicKey = await crypto.subtle.importKey('spki', spki, { name: 'RSA-OAEP', hash: 'SHA-256' }, false, ['wrapKey']);
  const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt']);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const wrapped = await crypto.subtle.wrapKey('raw', key, publicKey, 'RSA-OAEP');
  const additionalData = new TextEncoder().encode(challenge.ticket);
  const ciphertext = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData }, key, bytes);
  return {ticket: challenge.ticket, wrapped: encode(wrapped), iv: encode(iv), ciphertext: encode(ciphertext)};
}

function credentialEntry(card, id, credential, endpoints, refresh) {
  const targets = Object.entries(endpoints).filter(([, ep]) => ep.kind === 'api' && ep.address.startsWith('https://'));
  if (!targets.length) {
    add(card, 'p', '请先添加 HTTPS API 接入点，再录入密钥。', 'muted');
    return;
  }
  if (!globalThis.crypto?.subtle || !globalThis.isSecureContext) {
    add(card, 'p', '当前宿主没有提供安全的 Web Crypto 环境，已关闭密钥输入。请改用本机命令。');
    return;
  }
  const box = add(card, 'div');
  function open() {
    box.replaceChildren();
    add(box, 'p', '仅在可信宿主中操作。远程访问请使用受保护的连接。请核对授权地址，密钥将发送给该地址下的服务。');
    const select = add(box, 'select');
    select.setAttribute('aria-label', '密钥授权地址');
    add(select, 'option', '请选择 HTTPS 接入点').value = '';
    for (const [k, ep] of targets) add(select, 'option', ep.name + ' · ' + ep.address).value = k;
    const target = add(box, 'p', '', 'accent');
    const input = add(box, 'input');
    input.type = 'password';
    input.autocomplete = 'new-password';
    input.spellcheck = false;
    input.maxLength = 4096;
    input.placeholder = '粘贴 API Key';
    input.setAttribute('aria-label', 'API Key');
    input.disabled = true;
    const save = click(box, credential.configured ? '确认替换并授权' : '加密保存并授权', async () => {
      const endpoint = select.value;
      const address = endpoints[endpoint]?.address;
      const bytes = new TextEncoder().encode(input.value.trim());
      input.value = '';
      try {
        if (!bytes.length || !address) throw Error('请选择接入点并填写密钥');
        const challenge = await tool('studio_credential_begin', {credential: id, endpoint});
        if (challenge.address !== address) throw Error('授权地址已更改，请刷新设置');
        const encrypted = await encryptCredential(challenge, bytes);
        await tool('studio_credential_save', encrypted);
        await refresh();
        S.textContent = '已加密保存，尚未向服务商验证密钥。';
      } finally {
        bytes.fill(0);
      }
    }, false, 'primary');
    save.disabled = true;
    select.onchange = () => {
      input.value = '';
      input.disabled = save.disabled = !select.value;
      target.textContent = endpoints[select.value]?.address || '';
    };
    click(box, '取消', () => { input.value = ''; box.replaceChildren(); });
  }
  click(card, credential.configured ? '更换 API Key' : '录入 API Key', open, false, 'primary');
}
