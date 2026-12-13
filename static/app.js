const $ = selector => document.querySelector(selector);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const fmt = date => date ? date.split('-').reverse().join('/') : '—';
const turns = {2:'overnight', 3:'morning', 4:'morning', 5:'afternoon'};
const days = ['Segunda','Terça','Quarta','Quinta','Sexta','Sábado'];
let me, data, tab = 'Escalas', filter = 'all';
let employeeFilter = 'active';
let m = new Date().toLocaleDateString('sv-SE').slice(0,7);
let authorizationTarget = null;


// Comunicação com o servidor
async function api(action, payload) {
    const response = await fetch('/api/' + action, payload === undefined ? {} : {
        method: 'POST', headers: {'Content-Type':'application/json','X-CSRF':me?.csrf || ''},
        body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.error);
    return result;
}
function msg(value, error = false) {
    const element = $('#message');
    const message = String(value?.message || value || '').trim();

    element.textContent = message;
    element.hidden = !message;
    element.className = message
        ? (error ? 'error' : 'success')
        : '';
}
async function load() {
    data = await api('data?month=' + m);
    render();
}
async function act(action, payload) {
    try { await api(action, payload); await load(); msg('Alteração salva.'); }
    catch (error) { msg(error, true); }
}
async function start() {
    try {
        me = await api('me');
        $('#login').hidden = true;
        $('#app').hidden = false;
        $('#logout').hidden = false;
        await load();
    } catch (error) {
        if (me) msg(error, true);
        else $('#login').hidden = false;
    }
}

// Componentes reutilizáveis
function btn(action, label, style = '') {
    return `<button type="button" data-action="${action}" class="${style}">${label}</button>`;
}
function field(label, name, type = 'text', value = '') {
    return `<label>${label}<input name="${name}" type="${type}" value="${esc(value)}" required></label>`;
}
function form(action, body) {
    return `<form class="entry-form" data-form="${action}">${body}<button type="submit">Salvar</button></form>`;
}
function heading(title, description) {
    return `<div class="page-heading"><div><h1>${title}</h1><p>${description}</p></div></div>`;
}
function table(headers, rows, cls = '') {
    return `<div class="scroll"><table class="${cls}"><thead><tr>${headers.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows || `<tr><td colspan="${headers.length}" class="empty">Nenhum registro encontrado.</td></tr>`}</tbody></table></div>`;
}
function opts(id, all = false, slot = null) {
    return '<option value="">— Selecione —</option>' + data.employees
        .filter(e => all || e.id === id || (e.active && (!turns[slot] || e[turns[slot]])))
        .map(e => `<option value="${e.id}" ${e.id === id ? 'selected' : ''}>${esc(e.name)}${e.active ? '' : ' (inativo)'}</option>`).join('');
}
function dayopts(day) {
    return days.map((name,i)=>`<option value="${i+1}" ${day === i+1 ? 'selected' : ''}>${name}</option>`).join('');
}
function teamSelect(employee = {}) {
    const overnight = Number(employee.overnight ?? 0);
    const morning = Number(employee.morning ?? 1);
    const afternoon = Number(employee.afternoon ?? 1);

    const night = overnight === 1 && !morning && !afternoon;
    const daytime = !overnight && morning === 1 && afternoon === 1;

    return `
        <select name="team" aria-label="Equipe" required>
            ${!night && !daytime
                ? '<option value="" selected>Corrigir equipe</option>'
                : ''}

            <option value="daytime" ${daytime ? 'selected' : ''}>
                Manhã e tarde
            </option>

            <option value="overnight" ${night ? 'selected' : ''}>
                Madrugada
            </option>
        </select>
    `;
}
function stats() {
    const closedDays = data.closed_days || [];

    const shifts = data.shifts.filter(s =>
        !closedDays.some(c => c.day === s.day)
    );

    const items = [
        [
            'Funcionários ativos',
            data.employees.filter(e => e.active).length
        ],
        [
            'Domingos e feriados',
            new Set(shifts.map(s => s.day)).size
        ],
        [
            'Escalas preenchidas',
            shifts.filter(s => s.employee).length
        ],
        [
            'Vagas pendentes',
            shifts.filter(s => !s.employee).length
        ],
        [
            'Dias de fechamento',
            closedDays.length
        ]
    ];

    return `
        <div class="stats">
            ${items.map(([label, n], i) => `
                <div class="stat stat-${i}">
                    <span>${label}</span>
                    <b>${n}</b>
                </div>
            `).join('')}
        </div>
    `;
}

// Escala mensal
function getWeekday(date) {
    if (!date) return '—';

    const weekday = new Date(date + 'T12:00:00')
        .toLocaleDateString('pt-BR', {
            weekday: 'long'
        });

    return weekday.toUpperCase();
}


function renderOff(s, weekday) {
    if (s.off_status === 'pending') {
        return `
            <div class="off-details">
                <span class="tag holiday">
                    Aguardando autorização
                </span>

                <small>
                    Folga original:
                    ${getWeekday(s.original_off)}
                    — ${fmt(s.original_off)}
                </small>

                <input type="hidden" name="off" value="">
            </div>
        `;
    }

    if (s.off_status === 'authorized') {
        return `
            <div class="off-details">
                <span class="tag active">
                    Folga autorizada
                </span>

                <strong>${getWeekday(s.off)}</strong>

                <span>${fmt(s.off)}</span>

                <small>
                    Original:
                    ${getWeekday(s.original_off)}
                    — ${fmt(s.original_off)}
                </small>

                ${s.authorization_reason
                    ? `<small>
                        Motivo: ${esc(s.authorization_reason)}
                       </small>`
                    : ''}
            </div>
        `;
    }

    if (s.off || s.off_status === 'normal') {
        const offDate = s.off || s.original_off;

        return `
            <div class="off-details">
                <strong>${getWeekday(offDate)}</strong>

                <input
                    name="off"
                    type="date"
                    value="${esc(offDate)}"
                    readonly>
            </div>
        `;
    }

    return `
        ${weekday === 'domingo'
            ? '<span class="warn">Folga pendente</span>'
            : '<span class="tag">Feriado remunerado</span>'}

        <input type="hidden" name="off" value="">
    `;
}

function renderShiftActions(s) {
        if ([0, 1].includes(s.slot)) {
        return `
            <span class="tag">
                Escala anterior
            </span>
        `;
    }
    if (s.off_status === 'authorized') {
        return `
            <span class="tag active">
                Autorizado
            </span>
        `;
    }

    if (
        s.off_status === 'pending'
        && s.employee
        && me.role === 'admin'
    ) {
        return `
            <div class="row-actions">
                ${btn('shift', 'Salvar', 'secondary')}
                ${btn('authorize_off', 'Autorizar folga')}
            </div>
        `;
    }

    return btn('shift', 'Salvar', 'secondary');
}

function renderSchedule() {
    const locked = data.meta.locked;
    const closedDays = data.closed_days || [];

    const rows = data.shifts
        .filter(s => !closedDays.some(c => c.day === s.day))
        .sort((a, b) =>
            a.day.localeCompare(b.day) || a.slot - b.slot
        );

    const groups = [...new Set([
        ...rows.map(s => s.day),
        ...closedDays.map(c => c.day)
    ])].sort();

    const body = groups.map(day => {
        const holiday = data.holidays.find(h => h.day === day);
        const closed = closedDays.find(c => c.day === day);
        const shifts = rows.filter(s => s.day === day);

        const weekday = new Date(day + 'T12:00:00')
            .toLocaleDateString('pt-BR', {
                weekday: 'long'
            });

        if (closed) {
            return `
                <tr class="date-start closed-day">
                    <td colspan="5">
                        <strong>${fmt(day)}</strong>
                        <span>${esc(weekday)}</span>

                        <span class="tag holiday">
                            ${esc(closed.name)}
                        </span>

                        <span class="tag">
                            Estabelecimento fechado
                        </span>
                    </td>
                </tr>
            `;
        }
        return `<tr class="date-start" data-group="${day}"><td colspan="5"><strong>${fmt(day)}</strong> <span>${esc(weekday)}</span> ${holiday?`<span class="tag holiday">${esc(holiday.name)}</span>`:''}</td></tr>` + shifts.map(s=>{
            const conflict = data.absences.find(a =>
                a.employee === s.employee
                && a.start <= s.day
                && a.end >= s.day
            );

            const conflictLabels = {
                'Folga': 'Conflito de folga',
                'Férias': 'Funcionário de férias',
                'Afastamento': 'Funcionário afastado'
            };
            const authorized = s.off_status === 'authorized';
            const legacy = [0, 1].includes(s.slot);
            const readOnly = authorized || legacy;

            return `
                <tr
                    data-day="${s.day}"
                    data-slot="${s.slot}"
                    data-turn="${turns[s.slot] || 'legacy'}">

                    <td>
                        <span class="turn ${turns[s.slot] || 'legacy'}">
                            ${esc(s.turn)}
                        </span>

                        ${conflict
                            ? `<span class="warn">
                                ${esc(conflictLabels[conflict.kind]
                                    || 'Indisponível')}
                            </span>`
                            : ''}

                        ${!s.employee
                            ? '<span class="warn">Pendente</span>'
                            : ''}
                    </td>

                    <td>
                        <select
                            name="employee"
                            aria-label="Funcionário"
                            ${readOnly ? 'disabled' : ''}

                            ${opts(s.employee, false, s.slot)}
                        </select>
                    </td>

                    <td>
                        <input
                            name="hours"
                            aria-label="Horário"
                            value="${esc(s.hours)}"
                            ${readOnly ? 'readonly' : ''}>
                    </td>

                    <td>
                        ${renderOff(s, weekday)}
                    </td>

                    <td>
                        ${renderShiftActions(s)}
                    </td>
                </tr>
            `;
        }).join('');
    }).join('');
    const distribution = data.employees.filter(e=>e.active||rows.some(s=>s.employee===e.id)).map(e=>({name:e.name,count:rows.filter(s=>s.employee===e.id).length}));
    const max = Math.max(1,...distribution.map(e=>e.count));
        const competence = new Date(m + '-01T12:00:00')
        .toLocaleDateString('pt-BR', {
            month: 'long',
            year: 'numeric'
        })
        .toUpperCase();

    return `
        <div class="print-heading">
            <h1>ESCALA MENSAL</h1>
            <h2>${esc(competence)}</h2>
            <p>Domingos e feriados</p>
        </div>
    ` + heading(
        'Escala mensal',
        'Organize os domingos e feriados da equipe.'
    ) +`<div class="toolbar"><label class="month-label">Competência<input id="month" type="month" value="${m}"></label><div class="actions">${btn('generate','Gerar escala')}${btn('regenerate','Regerar escala','secondary')}${btn('lock',locked?'Desbloquear mês':'Bloquear mês','secondary')}<a class="btn secondary" href="/api/export?month=${m}">Excel</a>${btn('print','Imprimir / PDF','secondary')}</div></div>${stats()}<div class="section-heading"><h2>Escala por data</h2><span class="tag no-print ${locked?'holiday':'active'}">${locked?'Mês bloqueado':'Mês aberto'}</span></div><div class="filters" aria-label="Filtrar turnos">${[['all','Todos'],['overnight','Madrugada'],['morning','Manhã'],['afternoon','Tarde']].map(([v,l])=>`<button type="button" data-filter="${v}" class="${filter===v?'selected':'secondary'}">${l}</button>`).join('')}</div>${table(['Turno','Funcionário','Horário','Folga','Ação'],body,'schedule-table')}<p id="filter-empty" class="empty" hidden>Nenhum turno neste filtro.</p><div class="bottom-grid"><div class="panel"><h2>Distribuição de escalas</h2><p class="muted">Total por funcionário no mês inteiro</p><div class="distribution">${distribution.map(e=>`<div class="distribution-item"><span>${esc(e.name)}</span><div class="track"><progress class="distribution-bar" value="${e.count}" max="${max}"></progress></div><b>${e.count}</b></div>`).join('')||'<p>Nenhum funcionário.</p>'}</div></div><div class="panel"><h2>Observações</h2><textarea id="notes" placeholder="Adicione observações sobre este mês...">${esc(data.meta.notes)}</textarea>${btn('notes','Salvar observações')}<p class="muted">Confira descanso semanal, jornada e convenção coletiva antes de publicar.</p></div></div>
    <div class="print-notes">
        <h2>Observações</h2>
        <p>${esc(data.meta.notes || 'Sem observações.')}</p>
    </div>
`;
}
function applyFilter() {
    const rows = [...document.querySelectorAll('.schedule-table tr[data-turn]')];
    rows.forEach(row=>row.hidden=filter!=='all' && row.dataset.turn!==filter);
    document.querySelectorAll('[data-group]').forEach(row => {
    row.hidden = !rows.some(r =>
        r.dataset.day === row.dataset.group && !r.hidden
    );
});
    document.querySelectorAll('[data-filter]').forEach(b=>{b.className=b.dataset.filter===filter?'selected':'secondary';b.setAttribute('aria-pressed',String(b.dataset.filter===filter));});
    if ($('#filter-empty')) $('#filter-empty').hidden=filter==='all'||rows.some(r=>!r.hidden);
}

// Funcionários, afastamentos, feriados e usuários
function renderEmployees() {
    const active = data.employees.filter(e => e.active);

    const daytime = active.filter(e =>
        e.morning && e.afternoon && !e.overnight
    );

    const overnight = active.filter(e =>
        e.overnight && !e.morning && !e.afternoon
    );

    const employees = data.employees.filter(e => {
        if (employeeFilter === 'active') {
            return e.active;
        }

        if (employeeFilter === 'inactive') {
            return !e.active;
        }

        return true;
    });

    const indicators = `
        <div class="stats">
            <div class="stat">
                <span>Funcionários ativos</span>
                <b>${active.length}</b>
            </div>

            <div class="stat">
                <span>Manhã e tarde</span>
                <b>${daytime.length}</b>
            </div>

            <div class="stat">
                <span>Madrugada</span>
                <b>${overnight.length}</b>
            </div>
        </div>
    `;

    const fields = `
        ${field('Nome', 'name')}

        <input type="hidden" name="day" value="1">

        <label>
            Equipe
            ${teamSelect()}
        </label>
    `;

    const filters = `
        <div class="filters">
            ${[
                ['active', 'Ativos'],
                ['inactive', 'Inativos'],
                ['all', 'Todos']
            ].map(([value, label]) => `
                <button
                    type="button"
                    data-employee-filter="${value}"
                    class="${employeeFilter === value
                        ? 'selected'
                        : 'secondary'}">
                    ${label}
                </button>
            `).join('')}
        </div>
    `;

    const rows = employees.map(e => `
        <tr data-id="${e.id}">
            <td>
                <input name="name" value="${esc(e.name)}">

                <input
                    type="hidden"
                    name="day"
                    value="${esc(e.day ?? 1)}">
            </td>

            <td>
                ${teamSelect(e)}
            </td>

            <td>
                <span class="tag ${e.active ? 'active' : ''}">
                    ${e.active ? 'Ativo' : 'Inativo'}
                </span>
            </td>

            <td>
                <div class="row-actions">
                    ${btn('edit', 'Salvar', 'secondary')}

                    ${btn(
                        'deactivate',
                        e.active ? 'Inativar' : 'Reativar',
                        e.active ? 'danger' : 'secondary'
                    )}
                </div>
            </td>
        </tr>
    `).join('');

    return heading(
        'Funcionários',
        'Gerencie os funcionários e suas equipes.'
    )
        + indicators
        + '<h2>Cadastrar funcionário</h2>'
        + form('employee', fields)
        + '<h2>Equipe cadastrada</h2>'
        + filters
        + table(
            ['Nome', 'Equipe', 'Situação', 'Ações'],
            rows,
            'employee-table'
        )
        + '<p class="muted">Inativar preserva o histórico.</p>';
}
function renderAbsences() {
    const isAdmin = me.role === 'admin';

    const fields = `
        <label>
            Funcionário

            <select name="employee" required>
                ${opts(null)}
            </select>
        </label>

        ${field('Início', 'start', 'date')}

        ${field('Fim', 'end', 'date')}

        <label>
            Tipo

            <select name="kind" required>
                <option value="Férias">
                    Férias
                </option>

                <option value="Afastamento">
                    Afastamento
                </option>

                ${isAdmin ? `
                    <option value="Folga">
                        Folga solicitada
                    </option>
                ` : ''}
            </select>
        </label>
    `;

    const rows = data.absences.map(a => {
        const isOff = a.kind === 'Folga';

        const labels = {
            'Folga': 'Folga autorizada',
            'Férias': 'Férias',
            'Afastamento': 'Afastamento'
        };

        const styles = {
            'Folga': 'active',
            'Férias': '',
            'Afastamento': 'holiday'
        };

        const period = a.start === a.end
            ? fmt(a.start)
            : `${fmt(a.start)} a ${fmt(a.end)}`;

        return `
            <tr data-id="${a.id}">
                <td>${esc(a.name)}</td>

                <td>${period}</td>

                <td>
                    <span class="tag ${styles[a.kind] || ''}">
                        ${esc(labels[a.kind] || a.kind)}
                    </span>
                </td>

                <td>
                    ${isOff && !isAdmin
                        ? '<span class="tag">Somente administrador</span>'
                        : btn(
                            'remove_absence',
                            isOff ? 'Cancelar' : 'Excluir',
                            'danger'
                        )
                    }
                </td>
            </tr>
        `;
    }).join('');

    return heading(
        'Folgas, férias e afastamentos',
        'Gerencie a disponibilidade dos funcionários.'
    )
        + '<h2>Novo registro</h2>'
        + form('absence', fields)
        + '<h2>Registros cadastrados</h2>'
        + table(
            ['Funcionário', 'Período', 'Tipo', 'Ação'],
            rows
        );
}
function renderHolidays() {
    return heading('Feriados','Os feriados nacionais são incluídos automaticamente.')+form('holiday',field('Data','day','date')+field('Descrição','name'))+table(['Data','Descrição','Origem / ação'],data.holidays.map(a=>`<tr data-day="${a.day}"><td>${fmt(a.day)}</td><td>${esc(a.name)}</td><td>${a.automatic?'<span class="tag holiday">Feriado nacional</span>':btn('remove_holiday','Excluir','danger')}</td></tr>`).join(''));
}
function renderUsers() {
    return heading('Usuários','Cadastre acessos e defina permissões.')+form('user',field('Usuário','name')+field('Senha (mín. 12 caracteres)','password','password')+'<label>Perfil<select name="role"><option value="editor">Editor</option><option value="viewer">Consulta</option><option value="admin">Administrador</option></select></label>');
}
function render() {
    const views = {
        'Escalas': renderSchedule,
        'Funcionários': renderEmployees,
        'Folgas, férias e afastamentos': renderAbsences,
        'Feriados': renderHolidays,
        'Usuários': renderUsers
    };
    $('#nav').innerHTML=Object.keys(views).filter(t=>t!=='Usuários'||me.role==='admin').map(t=>`<button data-tab="${t}" class="${tab===t?'selected':'secondary'}">${t}</button>`).join('');
    $('#content').innerHTML=views[tab]();
    $('#content').querySelectorAll('button[data-action],form button').forEach(b=>{
        b.disabled=(me.role==='viewer'&&b.dataset.action!=='print')||(tab==='Escalas'&&data.meta.locked&&[
    'generate',
    'regenerate',
    'shift',
    'notes',
    'authorize_off'
].includes(b.dataset.action));
    });
    if(tab==='Escalas') applyFilter();
}

function employeePayload(payload) {
    const team = payload.team;

    if (!['daytime', 'overnight'].includes(team)) {
        throw new Error('Selecione uma equipe válida.');
    }

    payload.morning = team === 'daytime' ? 1 : 0;
    payload.afternoon = team === 'daytime' ? 1 : 0;
    payload.overnight = team === 'overnight' ? 1 : 0;

    delete payload.team;

    return payload;
}

// Autorização de folgas
function openAuthorizeOff(row) {
    if (me.role !== 'admin') {
        return msg(
            'Somente o administrador pode autorizar folgas.',
            true
        );
    }

    const shift = data.shifts.find(s =>
        s.day === row.dataset.day &&
        s.slot === Number(row.dataset.slot)
    );

    if (!shift || !shift.employee ||
        shift.off_status !== 'pending') {
        return msg(
            'Escala sem autorização pendente.',
            true
        );
    }

    authorizationTarget = {
        month: m,
        day: shift.day,
        slot: shift.slot
    };

    $('#authorizeOffForm').reset();

    $('#authorizationEmployee').textContent = shift.name;
    $('#authorizationTurn').textContent = shift.turn;
    $('#authorizationDay').textContent = fmt(shift.day);
    $('#authorizationOriginalOff').textContent = fmt(
        shift.original_off
    );

    $('#authorizeOffDialog').showModal();
}

function closeAuthorizeOff() {
    $('#authorizeOffDialog').close();
    authorizationTarget = null;
}

async function submitAuthorizeOff(event) {
    event.preventDefault();

    if (!authorizationTarget) return;

    const form = event.target;
    const fields = new FormData(form);
    const button = form.querySelector('[type="submit"]');

    const payload = {
        ...authorizationTarget,
        off: fields.get('off'),
        reason: (fields.get('reason') || '').trim()
    };

    button.disabled = true;

    try {
        await api('authorize_off', payload);
    } catch (error) {
        alert(error.message);
        return;
    } finally {
        button.disabled = false;
    }

    closeAuthorizeOff();

    try {
        await load();
        msg('Folga autorizada com sucesso.');
    } catch (error) {
        msg(
            'Folga autorizada, mas não foi possível atualizar a tela.',
            true
        );
    }
}
// Eventos da interface

$('#authorizeOffForm').onsubmit = submitAuthorizeOff;

$('#closeAuthorizeOff').onclick = closeAuthorizeOff;

$('#cancelAuthorizeOff').onclick = closeAuthorizeOff;

$('#authorizeOffDialog').addEventListener('close', () => {
    authorizationTarget = null;
});

// Eventos da interface
$('#loginForm').onsubmit=async e=>{e.preventDefault();try{await api('login',Object.fromEntries(new FormData(e.target)));await start();}catch(error){alert(error.message);}};
$('#logout').onclick=async()=>{await api('logout',{});location.reload();};
$('#nav').onclick=e=>{const b=e.target.closest('[data-tab]');if(b){tab=b.dataset.tab;render();}};
$('#content').onchange = e => {
    if (e.target.id === 'month' && e.target.value) {
        m = e.target.value;

        load().catch(error => msg(error, true));

        return;
    }

    const absenceForm = e.target.closest(
        'form[data-form="absence"]'
    );

    if (!absenceForm) return;

    const kind = absenceForm.elements.kind;
    const start = absenceForm.elements.start;
    const end = absenceForm.elements.end;

    if (kind.value === 'Folga') {
        end.value = start.value;
        end.readOnly = true;
    } else {
        end.readOnly = false;
    }
};
$('#content').onsubmit = e => {
    e.preventDefault();

    const action = e.target.dataset.form;
    const payload = Object.fromEntries(
        new FormData(e.target)
    );

    try {
        if (action === 'employee') {
            employeePayload(payload);
        }

        act(action, payload);
    } catch (error) {
        msg(error, true);
    }
};
$('#content').onclick=e=>{
        const employeeButton = e.target.closest(
        '[data-employee-filter]'
    );

    if (employeeButton) {
        employeeFilter = employeeButton.dataset.employeeFilter;
        render();
        return;
    }
    const f=e.target.closest('[data-filter]');if(f){filter=f.dataset.filter;applyFilter();return;}
    const b=e.target.closest('[data-action]');if(!b||b.disabled)return;
    let action=b.dataset.action;
    const row=b.closest('tr'), payload={month:m};
    if(action==='print')return window.print();

    if (action === 'authorize_off') {
        return openAuthorizeOff(row);
    }
    if(action==='notes')payload.notes=$('#notes').value;

    if(action==='shift'||action==='edit'){
        if(action==='edit'){action='employee';payload.id=row.dataset.id;}
        else Object.assign(payload,row.dataset);
        row.querySelectorAll('input,select').forEach(i=>payload[i.name]=i.value);
    }
    if(['deactivate','remove_absence'].includes(action))payload.id=row.dataset.id;
    if(action==='remove_holiday')payload.day=row.dataset.day;
    if(['deactivate','remove_absence','remove_holiday'].includes(action)&&!confirm('Confirmar alteração?'))return;
    if(action==='regenerate'&&!confirm('Deseja realmente regerar a escala deste mês?\n\nOs registros e ajustes manuais deste mês serão substituídos.'))return;
    try {
        if (action === 'employee') {
            employeePayload(payload);
        }

        act(action, payload);
    } catch (error) {
        msg(error, true);
    }
};
start();
