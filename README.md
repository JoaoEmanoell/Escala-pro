# Escala Pro

Sistema web de gestão de escalas de domingos e feriados, desenvolvido para automatizar a distribuição de funcionários, controlar folgas compensatórias e garantir a continuidade do revezamento entre meses e anos.

A aplicação possui arquitetura modular, interface web, banco de dados SQLite e ambiente de execução conteinerizado com Docker.

## Funcionalidades

### Gestão de funcionários

- Cadastro e edição de funcionários.
- Ativação e inativação de cadastros.
- Separação por equipes.
- Prevenção de cadastros duplicados.
- Preservação do histórico de funcionários desligados.

### Gestão de escalas

- Geração automática de escalas mensais.
- Revezamento contínuo entre meses e anos.
- Distribuição equilibrada de funcionários.
- Integração de domingos e feriados no mesmo revezamento.
- Edição manual das escalas.
- Controle da ordem cronológica de geração.
- Bloqueio e desbloqueio de competências.
- Registro de observações mensais.
- Prevenção de funcionários duplicados na mesma data.

### Gestão de folgas e afastamentos

- Cadastro de férias e afastamentos.
- Registro de folgas solicitadas.
- Controle de disponibilidade dos funcionários.
- Geração automática de folgas compensatórias.
- Identificação de conflitos com feriados.
- Autorização administrativa de datas alternativas.
- Registro das informações de autorização.

### Calendário

- Identificação automática de feriados nacionais brasileiros.
- Cadastro de feriados adicionais.
- Identificação dos dias de fechamento do estabelecimento.

### Relatórios

- Exportação de escalas para Excel.
- Impressão e exportação em PDF pelo navegador.
- Identificação dos turnos, horários e folgas.
- Apresentação das observações mensais.

### ### Segurança

- Autenticação de usuários.
- Armazenamento de senhas com PBKDF2-HMAC-SHA256.
- Utilização de salt aleatório e 600.000 iterações.
- Controle de sessões com expiração de 12 horas.
- Geração de tokens de sessão seguros.
- Proteção CSRF.
- Cookies com HttpOnly e SameSite.
- Controle de acesso por perfil.
- Restrição de operações administrativas.
- Bloqueio de login após cinco tentativas incorretas.
- Bloqueio temporário de 15 minutos.
- Controle de tentativas por usuário e endereço IP.
- Persistência dos bloqueios no banco de dados.
- Proteção contra tentativas simultâneas que ultrapassem o limite estabelecido.
- Configuração de credenciais por variáveis de ambiente.
- Exclusão de arquivos sensíveis do versionamento Git.
- Cabeçalhos HTTP de segurança.

## Tecnologias utilizadas

| Tecnologia | Finalidade |
|---|---|
| Python | Backend e regras de negócio |
| SQLite | Banco de dados relacional |
| SQL | Consultas e manipulação de dados |
| HTML5 | Estrutura da interface |
| CSS3 | Estilização e layout |
| JavaScript | Interatividade da interface |
| Docker | Conteinerização |
| Docker Compose | Gerenciamento do ambiente |
| OpenPyXL | Exportação para Excel |
| Holidays | Calendário de feriados |
| Python Dateutil | Cálculo de datas |
| Unittest | Testes automatizados |

## Estrutura do projeto

- `app.py` — Servidor HTTP, rotas e integração dos módulos.
- `database.py` — Conexão, tabelas e migrações do banco de dados.
- `security.py` — Recursos de segurança e proteção de senhas.
- `schedule.py` — Calendário, regras de negócio e geração de escalas.
- `actions.py` — Operações de cadastro, edição e autorização.
- `exports.py` — Exportação de relatórios.
- `static/` — Interface HTML, CSS e JavaScript.
- `test_app.py` — Testes automatizados.
- `requirements.txt` — Dependências Python.
- `Dockerfile` — Configuração da imagem Docker.
- `compose.yaml` — Configuração dos serviços e volumes.
- `README.md` — Documentação principal.
- `RELATORIO.md` — Documentação técnica.

## Regras de negócio

### Composição das equipes

O sistema está configurado para uma equipe de 13 funcionários:

- 3 funcionários exclusivos da madrugada.
- 10 funcionários com revezamento entre manhã e tarde.

### ### Distribuição dos turnos

| Turno | Quantidade | Horário |
|---|---:|---|
| Madrugada | 1 | 00:00–03:00 / 03:15–06:00 |
| Manhã — Piscina externa | 1 | 07:00–10:00 / 10:15–13:15 |
| Manhã — Limpeza | 1 | 07:00–10:15 / 10:30–13:15 |
| Tarde | 1 | 12:00–16:00 / 16:30–19:30 |

### Folgas compensatórias

- Madrugada de domingo: segunda-feira seguinte.
- Manhã de domingo: sábado anterior.
- Tarde de domingo: segunda-feira seguinte.
- Feriados durante a semana não geram folgas compensatórias.
- Conflitos com feriados exigem autorização administrativa.

### Dias de fechamento

- 1º de janeiro.
- Domingo de Páscoa.
- 25 de dezembro.
- 31 de dezembro.

## Instalação e execução

### Pré-requisitos

- Docker.
- Docker Compose.
- Git.

### Configuração do ambiente

Crie um arquivo `.env` a partir do `.env.example` e configure a variável `ADMIN_PASSWORD` com uma senha forte.

### Inicialização

```bash
docker compose up --build -d
```

Acesse a aplicação pelo endereço:

http://127.0.0.1:8000

### Encerramento

```bash
docker compose down
```

## Persistência de dados

O banco de dados SQLite é armazenado em um volume Docker persistente, permitindo preservar os registros durante a reconstrução dos containers.

## Testes automatizados

O projeto possui 73 testes automatizados utilizando Unittest.

Os testes abrangem:

- Geração de escalas.
- Revezamento entre meses e anos.
- Cadastro e validação de funcionários.
- Folgas e afastamentos.
- Feriados e dias de fechamento.
- Permissões administrativas.
- Exportação para Excel.
- Autenticação de usuários.
- Bloqueio de tentativas de login.
- Requisições HTTP simultâneas.
- Persistência dos bloqueios.
- Validação de credenciais.

### Executar os testes

```bash
docker compose exec web python -m unittest -v
```

### Último resultado validado

| Indicador | Resultado |
|---|---:|
| Testes executados | 73 |
| Testes aprovados | 73 |
| Falhas | 0 |
| Erros | 0 |
| Taxa de aprovação | 100% |

## Privacidade e segurança

Arquivos de banco de dados, backups e variáveis de ambiente são excluídos do versionamento por meio do `.gitignore`.

Os testes utilizam bancos temporários e credenciais fictícias.

A aplicação está configurada para execução local. A disponibilização pública exige configurações adicionais de segurança, incluindo HTTPS e infraestrutura adequada para produção.

## ## Desenvolvimento e qualidade do código

### Instalação das ferramentas de desenvolvimento

Para instalar as dependências utilizadas durante o desenvolvimento:

```bash
python -m pip install -r requirements-dev.txt
```

### Padronização e análise do código

O projeto utiliza Flake8 para verificar a qualidade e a padronização do código Python.

Para executar a análise:

```bash
python -m flake8
```

O projeto também utiliza:

- Autopep8: correção automática de formatação.
- Black: formatação consistente do código Python.

### Testes automatizados

Para executar os testes dentro do Docker:

```bash
docker compose exec web python -m unittest test_app -v
```

### Validações realizadas

- 73 testes automatizados aprovados.
- Zero falhas.
- Zero erros.
- Zero ocorrências no Flake8.


## Autor

João Emanoel Lopes
