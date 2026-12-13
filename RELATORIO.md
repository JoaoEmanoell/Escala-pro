# Escala Pro — Relatório Técnico

## 1. Visão geral

O Escala Pro é uma aplicação web destinada à gestão de escalas de domingos e feriados, com geração automática, controle de funcionários, folgas compensatórias, afastamentos e autorizações administrativas.

O sistema utiliza Python, SQLite, HTML, CSS e JavaScript, com arquitetura modular e execução em ambiente Docker.

## 2. Arquitetura

| Módulo | Responsabilidade |
|---|---|
| `app.py` | Servidor HTTP, rotas e integração dos módulos |
| `database.py` | Banco de dados, conexões e migrações |
| `security.py` | Segurança e proteção de senhas |
| `schedule.py` | Calendário, geração e regras de revezamento |
| `actions.py` | Operações administrativas e validações |
| `exports.py` | Exportação de relatórios |
| `static/` | Interface web |
| `test_app.py` | Testes automatizados |

A separação de responsabilidades facilita a manutenção, a identificação de problemas e a evolução do sistema.

## 3. Regras de negócio implementadas

### 3.1. Funcionários

- Cadastro, edição, ativação e inativação.
- Prevenção de cadastros ativos duplicados.
- Preservação do histórico de funcionários inativos.
- Separação entre equipe diurna e equipe da madrugada.
- Validação de disponibilidade por turno.

### 3.2. Escalas

- Geração automática mensal.
- Uma pessoa na madrugada.
- Duas pessoas pela manhã.
- Uma pessoa à tarde.
- Prevenção de funcionários duplicados na mesma data.
- Validação de disponibilidade.
- Edição manual com validações.
- Regeração explícita com confirmação.
- Bloqueio de meses.
- Proteção de escalas com folgas autorizadas.
- Controle cronológico da geração.

### 3.3. Revezamento

O algoritmo utiliza os seguintes critérios de prioridade:

1. Data da última participação.
2. Quantidade total de participações anteriores.
3. Quantidade de participações no turno correspondente.
4. Identificador do funcionário como desempate.

O histórico é considerado continuamente entre meses e anos.

Domingos e feriados integram a mesma sequência de revezamento.

A geração de meses fora da ordem cronológica é restringida para preservar a continuidade das escalas.

### 3.4. Folgas compensatórias

| Turno de domingo | Folga |
|---|---|
| Madrugada | Segunda-feira seguinte |
| Manhã — Piscina externa | Sábado anterior |
| Manhã — Limpeza | Sábado anterior |
| Tarde | Segunda-feira seguinte |

Feriados durante a semana não geram folgas compensatórias automáticas.

Quando uma folga coincide com um feriado, o funcionário permanece escalado e a folga fica pendente de autorização administrativa.

### 3.5. Autorizações administrativas

- Restrição de autorização ao administrador.
- Seleção de uma data alternativa.
- Validação da data escolhida.
- Prevenção de folgas duplicadas.
- Registro do responsável pela autorização.
- Registro da data e horário da autorização.
- Justificativa opcional.
- Proteção contra alterações comuns em escalas autorizadas.

### 3.6. Férias, afastamentos e folgas solicitadas

- Cadastro de períodos de indisponibilidade.
- Registro administrativo de folgas solicitadas para domingos.
- Prevenção de registros sobrepostos nas folgas solicitadas.
- Exclusão de funcionários indisponíveis durante a geração.
- Validação de disponibilidade durante a edição manual.
- Identificação visual de conflitos com escalas existentes.

### 3.7. Feriados e fechamentos

O calendário utiliza a biblioteca Holidays para identificação de feriados nacionais brasileiros.

O sistema permite o cadastro de feriados adicionais.

O estabelecimento permanece fechado nas seguintes datas:

- 1º de janeiro.
- Domingo de Páscoa.
- 25 de dezembro.
- 31 de dezembro.

Essas datas não recebem escalas e não consomem participações no revezamento.

## 4.## 4. Segurança

### 4.1. Autenticação e proteção de senhas

- Autenticação de usuários.
- Armazenamento de senhas com PBKDF2-HMAC-SHA256.
- Utilização de salt aleatório de 16 bytes.
- Aplicação de 600.000 iterações na derivação de senhas.
- Comparação segura de hashes com `hmac.compare_digest`.
- Geração de tokens de sessão criptograficamente seguros.
- Expiração de sessões após 12 horas.

### 4.2. Proteção contra tentativas excessivas de login

- Limite de cinco tentativas incorretas.
- Bloqueio temporário de 15 minutos.
- Controle por usuário e endereço IP.
- Persistência das tentativas no banco SQLite.
- Limpeza do contador após autenticação bem-sucedida.
- Controle transacional de requisições simultâneas.
- Validação dos tipos e conteúdos das credenciais.

### 4.3. Controle de acesso e proteção HTTP

- Proteção CSRF.
- Cookies com HttpOnly e SameSite Strict.
- Suporte ao atributo Secure mediante configuração HTTPS.
- Controle de acesso por perfil.
- Restrição de operações administrativas.
- Consultas SQL parametrizadas.
- Validação de operações de cadastro e edição.
- Cabeçalhos HTTP de segurança.
- Content Security Policy (CSP).

### 4.4. Proteção de informações sensíveis

- Configuração de credenciais por variáveis de ambiente.
- Disponibilização do arquivo `.env.example`.
- Exclusão de bancos de dados, backups e credenciais do versionamento Git.
- Exclusão de arquivos sensíveis durante a construção da imagem Docker.
- Utilização de bancos temporários e credenciais fictícias nos testes.
- Supressão da exibição de senhas temporárias durante os testes automatizados.

### 4.5. Limitações de segurança

A aplicação é destinada inicialmente à execução local.

A exposição pública exige infraestrutura adequada, HTTPS, revisão das configurações de sessão, monitoramento e auditoria complementar de segurança.

Os mecanismos implementados e os testes automatizados não garantem a ausência de todas as vulnerabilidades.

## 5. ## 5. Testes automatizados

Os testes são executados com Unittest, utilizando banco SQLite temporário, calendário controlado e credenciais fictícias.

### 5.1. Resultado da última execução

| Indicador | Resultado |
|---|---:|
| Data da execução | 13/12/2026 |
| Testes executados | 73 |
| Testes aprovados | 73 |
| Falhas | 0 |
| Erros | 0 |
| Taxa de aprovação | 100% |
| Tempo de execução | 18,968 segundos |

### 5.2. Cobertura funcional

- Geração mensal e anual.
- Distribuição de funcionários.
- Revezamento entre meses e anos.
- Integração de domingos e feriados.
- Cadastro e inativação de funcionários.
- Prevenção de duplicidades.
- Férias e afastamentos.
- Folgas solicitadas.
- Folgas compensatórias.
- Autorizações administrativas.
- Fechamento do estabelecimento.
- Bloqueio de meses.
- Regeração de escalas.
- Proteção do histórico.
- Ordem cronológica.
- Exportação para Excel.

### 5.3. Testes de segurança

- Hash de senhas.
- Registro de tentativas incorretas.
- Bloqueio após cinco tentativas.
- Expiração do bloqueio temporário.
- Limpeza do contador de tentativas.
- Isolamento das tentativas por usuário e IP.
- Persistência dos bloqueios.
- Controle de tentativas simultâneas.

### 5.4. Testes de integração HTTP

- Autenticação bem-sucedida.
- Rejeição de senhas incorretas.
- Validação de credenciais inválidas.
- Bloqueio de autenticação.
- Controle de requisições simultâneas.

### 5.5. Execução dos testes

```bash
docker compose exec web python -m unittest -v
```

### 5.6. Limitações dos testes

A aprovação de todos os testes demonstra que os cenários avaliados apresentaram os resultados esperados.

A cobertura percentual do código ainda não foi mensurada. A validação completa das rotas HTTP, da interface e da segurança permanece como oportunidade de melhoria.

### Resultado da última execução

| Indicador | Resultado |
|---|---:|
| Testes executados | 59 |
| Testes aprovados | 59 |
| Falhas | 0 |
| Erros | 0 |
| Tempo de execução | 11,167 segundos |

### Cobertura funcional

- Geração mensal e anual.
- Distribuição de funcionários.
- Revezamento entre meses e anos.
- Integração de domingos e feriados.
- Cadastro e inativação de funcionários.
- Prevenção de duplicidades.
- Férias e afastamentos.
- Folgas solicitadas.
- Folgas compensatórias.
- Autorizações administrativas.
- Fechamento do estabelecimento.
- Bloqueio de meses.
- Regeração de escalas.
- Proteção do histórico.
- Ordem cronológica.
- Exportação para Excel.
- Segurança de senhas.

Comando utilizado:

`docker compose exec web python -m unittest test_app -v`

## 6. Simulação anual de 2027

Foi realizada uma simulação utilizando uma cópia temporária do banco de dados real em memória.

As escalas existentes foram preservadas e os meses restantes foram gerados exclusivamente no ambiente temporário.

Nenhuma escala simulada foi gravada no banco original.

### 6.1. Integridade das escalas

| Indicador | Resultado |
|---|---:|
| Funcionários ativos | 13 |
| Funcionários da madrugada | 3 |
| Funcionários da manhã e tarde | 10 |
| Domingos com escalas | 51 |
| Feriados adicionais com escalas | 9 |
| Total de datas com escalas | 60 |
| Total de turnos | 240 |
| Turnos preenchidos | 240 |
| Turnos vazios | 0 |
| Funcionários inativos ou inexistentes | 0 |
| Turnos incompatíveis | 0 |
| Funcionários duplicados na mesma data | 0 |

### 6.2. Equilíbrio da madrugada

| Indicador | Participações |
|---|---:|
| Maior quantidade anual individual | 21 |
| Menor quantidade anual individual | 19 |
| Média individual | 20 |
| Diferença máxima | 2 |

A diferença anual decorre das escalas existentes anteriormente.

Na geração automática de março a dezembro, a sequência de revezamento foi mantida continuamente, com distribuição de 16, 17 e 17 participações.

Não foi necessário modificar o algoritmo para forçar igualdade anual.

### 6.3. Equilíbrio da equipe diurna

| Indicador | Resultado |
|---|---:|
| Participações totais | 180 |
| Média individual | 18 |
| Maior quantidade individual | 19 |
| Menor quantidade individual | 17 |
| Funcionários com exatamente 18 participações | 8 |
| Diferença máxima | 2 |

A distribuição total apresentou bom equilíbrio.

A igualdade exata entre piscina externa, limpeza e tarde não é garantida, pois o algoritmo prioriza a continuidade do revezamento.

### 6.4. Validação das folgas

| Indicador | Resultado |
|---|---:|
| Turnos de domingo | 204 |
| Turnos de feriados durante a semana | 36 |
| Folgas incorretas | 0 |
| Folgas duplicadas | 0 |
| Folgas pendentes de autorização | 8 |

As oito pendências correspondem a conflitos previstos entre folgas compensatórias e feriados.

### 6.5. Validação dos fechamentos

| Data | Fechamento | Turnos gerados |
|---|---|---:|
| 01/01/2027 | Ano-Novo | 0 |
| 28/03/2027 | Páscoa | 0 |
| 25/12/2027 | Natal | 0 |
| 31/12/2027 | Réveillon | 0 |

Todos os fechamentos foram respeitados na simulação.

## 7. Regularização do histórico

Durante a revisão técnica, foram identificados registros antigos incompatíveis com as equipes atuais e escalas futuras contendo funcionários desligados.

Foram realizadas correções pontuais mediante confirmação do responsável.

As alterações utilizaram as funções de validação do próprio sistema e transações SQLite.

Também foram removidos registros de escalas utilizados exclusivamente para testes, após a realização de backup.

Os cadastros inativos foram preservados.

## 8. Interface e relatórios

Melhorias implementadas:

- Organização visual das escalas por data.
- Separação dos turnos.
- Exibição dos horários completos.
- Identificação do dia da semana das folgas.
- Filtros de funcionários ativos e inativos.
- Identificação de conflitos.
- Interface de autorização administrativa.
- Exportação para Excel.
- Layout de impressão em PDF.
- Identificação da competência mensal.
- Exibição das observações mensais.

O layout de impressão foi verificado visualmente em uma escala mensal.

A validação visual completa das funcionalidades permanece pendente.

## 9. Ambiente Docker

A execução da aplicação foi validada utilizando Docker Compose.

O ambiente utiliza armazenamento persistente para o banco SQLite.

Operações verificadas:

- Construção da imagem.
- Inicialização do container.
- Execução dos testes.
- Consultas ao banco de dados.
- Backup SQLite.
- Simulação anual em memória.
- Correções transacionais de registros.

A restauração completa de backups e a persistência após diferentes cenários de atualização ainda devem ser testadas.

## 10. ## 10. Situação das pendências anteriores

| Pendência | Situação |
|---|---|
| Ausência de operação de regeração | Resolvida |
| Folgas conflitantes com feriados | Resolvida |
| Geração fora da ordem cronológica | Resolvida |
| Criação de turnos antigos pela edição | Resolvida |
| Calendário real não utilizado nas validações | Validado em simulação |
| Execução em Docker não validada | Resolvida |
| Equilíbrio total das equipes | Validado no cenário simulado |
| Ausência de limite de tentativas de login | Resolvida |
| Tentativas simultâneas de autenticação | Validado por testes |
| Persistência dos bloqueios de login | Validada |
| Exibição de senhas temporárias nos testes | Resolvida |
| Proteção de arquivos sensíveis no Git | Configurada |
| Proteção de arquivos sensíveis no Docker | Configurada |
| Configuração de credenciais por variáveis de ambiente | Implementada |
| Testes de integração HTTP | Parcialmente implementados |
| Seleção gulosa em cenários complexos | Monitoramento necessário |
| Preenchimento automático de vagas existentes | Pendente |
| Substituição automática após afastamento posterior | Pendente |
| Restauração completa de backups | Pendente |
| Mensuração da cobertura de código | Pendente |
| Auditoria completa de segurança | Pendente |
| Validação visual completa | Pendente |
| Validação completa da legislação trabalhista | Fora do escopo atual |

## 11. Limitações e melhorias futuras

- Implementar alocação conjunta para cenários complexos de indisponibilidade.
- Permitir o preenchimento automático de vagas existentes.
- Aprimorar o equilíbrio individual entre tipos de turno, sem prejudicar o revezamento.
- Ampliar os testes de integração HTTP.
- Ampliar a auditoria de segurança.
- Validar a restauração de backups.
- Avaliar o registro opcional da data de desligamento.
- Avaliar conflitos entre folgas compensatórias e outros períodos de indisponibilidade.
- Definir o tratamento de folgas coincidentes com fechamentos que não sejam feriados.
- Avaliar requisitos de jornada, descanso e convenções coletivas antes de uma implantação operacional definitiva.

O sistema não realiza cálculos de remuneração.

## 12. ## 12. Conclusão técnica

O Escala Pro apresentou evolução significativa em arquitetura, regras de negócio, segurança, organização visual e testes automatizados.

A aplicação possui arquitetura modular, banco de dados relacional, ambiente Docker e mecanismos de autenticação e controle de acesso.

A última execução registrou 73 testes automatizados aprovados, sem falhas ou erros, incluindo testes de integração HTTP e autenticação simultânea.

A simulação anual apresentou 240 turnos preenchidos, nenhuma incompatibilidade, nenhuma duplicidade de funcionários e nenhuma inconsistência nas datas das folgas verificadas.

Os resultados demonstram que o algoritmo atende ao cenário anual analisado, preservando a continuidade do revezamento entre meses e anos.

As melhorias de segurança incluem proteção de senhas, controle de sessões, limitação de tentativas de autenticação e proteção de arquivos sensíveis.

O projeto encontra-se em fase final de preparação para publicação do código-fonte no GitHub.

A implantação em ambiente de produção ainda depende de verificações complementares de segurança, integração, interface, infraestrutura e conformidade trabalhista.

O desenvolvimento seguirá com manutenção, aprimoramento das funcionalidades e ampliação dos testes automatizados.
