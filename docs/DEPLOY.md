# Deploy e exposição de rede

> Este runbook cobre o mínimo de segurança para executar o painel antes da
> autenticação da Etapa 2. **Não publique o painel na internet** enquanto não
> houver autenticação e CSRF completos.

## Modo padrão (sem proxy)

O gate de loopback usa o endereço do socket (`request.client.host`). Para
manter `/sessions`, `/collect` com renovação automática e `/plugins/*/collect`
restritos à máquina local:

```bash
uv run uvicorn corretor.main:app --host 127.0.0.1 --port 8000
```

Configuração recomendada no `.env`:

```dotenv
ENVIRONMENT=production
SESSION_RENEWAL_LOCAL_ONLY=true
```

Com `ENVIRONMENT=production`, `/docs`, `/redoc` e `/openapi.json` ficam
desabilitados (404).

O app **não lê `X-Forwarded-For` por conta própria**. Um header forjado não
burla o gate; o endereço considerado é sempre o do socket.

## Reverse proxy no mesmo host

Se houver nginx/Caddy na mesma máquina, todo request chega ao uvicorn como
`127.0.0.1`. Nesse cenário, o gate de loopback sozinho não distingue o cliente
real. Inicie o uvicorn confiando apenas no proxy local:

```bash
uv run uvicorn corretor.main:app \
  --host 127.0.0.1 --port 8000 \
  --proxy-headers \
  --forwarded-allow-ips=127.0.0.1
```

- `--forwarded-allow-ips` deve apontar **somente** para o endereço do proxy.
  Nunca use `*` em produção.
- O proxy deve sobrescrever o header, não repassar o valor enviado pelo cliente:

  ```nginx
  proxy_set_header X-Forwarded-For $remote_addr;
  proxy_set_header X-Forwarded-Proto $scheme;
  proxy_set_header Host $host;
  ```

  `$remote_addr` sobrescreve qualquer `X-Forwarded-For` enviado pelo cliente;
  evite `$proxy_add_x_forwarded_for` se o uvicorn confiar no proxy.

- Sem `--proxy-headers`, o comportamento permanece o do modo padrão (socket).
- Com proxy, o `POST /collect` e os botões de renovação continuam exigindo que
  o cliente real seja loopback (`SESSION_RENEWAL_LOCAL_ONLY=true`). Para acesso
  da equipe, espere a autenticação da Etapa 2.

## Checklist antes de expor na LAN

- [ ] `SESSION_RENEWAL_LOCAL_ONLY=true`.
- [ ] `ENVIRONMENT=production` (docs automáticas fechadas).
- [ ] Proxy configurado com `--proxy-headers` e `forwarded-allow-ips` restrito.
- [ ] Autenticação/CSRF da Etapa 2 concluídos antes de qualquer acesso remoto.
- [ ] `data/`, `.env`, banco e evidências fora do versionamento.
- [ ] Retenção de evidências e screenshots de sessão validada
  (`corretor purge-evidence`).
