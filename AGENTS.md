# AGENTS.md

## Execução em Segundo Plano (Systemd User Service)

**Atenção:** O ModBot roda continuamente em segundo plano nesta máquina como um serviço `systemd` de usuário e inicia automaticamente no boot.

- **Arquivo do serviço:** `/home/admin-dudu/.config/systemd/user/modbot.service`
- **Comando executado:** `/home/admin-dudu/ModBot/.venv/bin/modbot start`
- **Diretório de trabalho:** `/home/admin-dudu/ModBot`
- **Persistência no boot:** Habilitado em `default.target` com `Linger=yes` para o usuário `admin-dudu` (inicia mesmo sem login ativo e permanece rodando após logout).
- **Reinício automático:** `Restart=always` com `RestartSec=5`.

### Regras para Agentes

- **Não inicie outra instância manualmente** (como `uv run modbot` ou `.venv/bin/modbot start`) enquanto o serviço estiver ativo, para evitar conflito de sessão com o Discord e acesso concorrente ao banco SQLite.
- Após alterar o código ou dependências do bot, reinicie o serviço pelo `systemd` em vez de rodar o bot diretamente no terminal.

### Comandos de Gerenciamento

```bash
# Verificar status do serviço
systemctl --user status modbot.service

# Reiniciar o bot (ex.: após alterações no código)
systemctl --user restart modbot.service

# Parar / iniciar manualmente
systemctl --user stop modbot.service
systemctl --user start modbot.service

# Acompanhar logs em tempo real
journalctl --user -u modbot.service -f
```
