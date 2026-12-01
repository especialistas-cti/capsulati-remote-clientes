#!/usr/bin/env python3
"""Aplica a identidade Capsula TI em um checkout do RustDesk (testado com a tag 1.5.3).

Uso (na raiz do código do RustDesk):
    python3 capsulati/scripts/aplicar_marca.py --edicao cliente --plataforma windows \
        --host acesso.exemplo.com.br --key "<conteúdo de id_ed25519.pub>"

Cada alteração confere o texto original e para a compilação com erro claro se o RustDesk
tiver mudado. Nada é aplicado "às cegas".

O que muda:
  1. A configuração da edição (nome, tipo de conexão, servidor e chave) fica EMBUTIDA no
     binário. O cliente não lê custom.txt externo, então nenhum arquivo colocado ao lado do
     executável consegue alterar servidor ou comportamento.
  2. Servidor e chave padrão do código passam a ser os da Capsula TI.
  3. Ícones, logotipos e metadados (Windows e macOS) com a marca Capsula TI.
"""
import argparse, base64, json, os, re, shutil, sys
from pathlib import Path

# O console do Windows no Actions usa cp1252 e não imprime "✓" nem acentos.
for _fluxo in (sys.stdout, sys.stderr):
    if hasattr(_fluxo, 'reconfigure'):
        _fluxo.reconfigure(encoding='utf-8', errors='replace')

AQUI = Path(__file__).resolve().parent.parent
TAG_TESTADA = '1.5.3'


class ErroMarca(SystemExit):
    pass


def falhar(msg):
    print(f'::error::{msg}', file=sys.stderr)
    raise ErroMarca(1)


def substituir(caminho, antigo, novo, vezes=1, regex=False):
    p = Path(caminho)
    if not p.is_file():
        falhar(f'Arquivo não encontrado: {caminho}')
    texto = p.read_text(encoding='utf-8')
    if regex:
        achados = len(re.findall(antigo, texto, flags=re.M))
    else:
        achados = texto.count(antigo)
    if achados != vezes:
        falhar(f'{caminho}: esperava {vezes} ocorrência(s) de {antigo!r}, encontrei {achados}. '
               f'O RustDesk mudou; revise scripts/aplicar_marca.py (testado com {TAG_TESTADA}).')
    texto = re.sub(antigo, novo, texto, flags=re.M) if regex else texto.replace(antigo, novo)
    p.write_text(texto, encoding='utf-8')
    print(f'  ✓ {caminho}')


def copiar(origem, destino):
    origem, destino = AQUI / origem, Path(destino)
    if not origem.is_file():
        falhar(f'Arquivo de marca ausente: {origem}')
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(origem, destino)
    print(f'  ✓ {destino}')


def carregar_edicao(nome, host, key):
    arq = AQUI / 'edicoes' / f'{nome}.json'
    if not arq.is_file():
        falhar(f'Edição desconhecida: {nome}')
    host = (host or '').strip()
    key = (key or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9.-]+(:\d{1,5})?', host):
        falhar('RUSTDESK_HOST inválido ou vazio. Informe o nome ou IP público do servidor (ex.: acesso.capsulati.com.br).')
    try:
        if len(base64.b64decode(key, validate=True)) != 32:
            raise ValueError
    except Exception:
        falhar('RUSTDESK_KEY inválida. Use o conteúdo de /opt/capsulati-remote/data/id_ed25519.pub (44 caracteres).')
    bruto = arq.read_text(encoding='utf-8').replace('{{HOST}}', host).replace('{{KEY}}', key)
    dados = json.loads(bruto)
    meta, custom = dados['capsulati'], dados['custom']
    app = custom.get('app-name', '')
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9-]{2,30}', app):
        falhar(f'app-name "{app}" inválido: use letras, números e hífen, sem espaços ou acentos.')
    if custom.get('conn-type', '') not in ('', 'incoming', 'outgoing'):
        falhar('conn-type deve ser "incoming", "outgoing" ou vazio.')
    if not re.fullmatch(r'[a-z0-9]+(\.[a-z0-9-]+)+', meta.get('bundle_id', '')):
        falhar('bundle_id inválido.')
    return meta, custom, host, key


def config_embutida(custom):
    Path('src/capsulati_custom.json').write_text(json.dumps(custom, ensure_ascii=False, indent=1), encoding='utf-8')
    print('  ✓ src/capsulati_custom.json')
    # read_custom_client: separa a aplicação da configuração da verificação de assinatura.
    substituir('src/common.rs',
               '    let Ok(mut data) =\n'
               '        serde_json::from_slice::<std::collections::HashMap<String, serde_json::Value>>(&data)\n',
               '    apply_custom_client_json(&data);\n'
               '}\n\n'
               '/// Capsula TI: aplica uma configuração de cliente personalizado já validada.\n'
               'pub fn apply_custom_client_json(data: &[u8]) {\n'
               '    let Ok(mut data) =\n'
               '        serde_json::from_slice::<std::collections::HashMap<String, serde_json::Value>>(data)\n')
    # load_custom_client: usa somente a configuração embutida na compilação.
    substituir('src/common.rs',
               'pub fn load_custom_client() {\n',
               'pub fn load_custom_client() {\n'
               '    // Capsula TI: configuração da edição embutida na compilação. Não lê custom.txt\n'
               '    // externo, para que nenhum arquivo ao lado do executável altere o cliente.\n'
               '    apply_custom_client_json(include_bytes!("capsulati_custom.json"));\n'
               '}\n\n'
               '#[allow(dead_code)]\n'
               'fn load_custom_client_upstream() {\n')


def servidor_padrao(host, key):
    cfg = 'libs/hbb_common/src/config.rs'
    substituir(cfg, 'pub const RENDEZVOUS_SERVERS: &[&str] = &["rs-ny.rustdesk.com"];',
               f'pub const RENDEZVOUS_SERVERS: &[&str] = &["{host}"];')
    substituir(cfg, r'^pub const RS_PUB_KEY: &str = "[A-Za-z0-9+/=]{44}";$',
               f'pub const RS_PUB_KEY: &str = "{key}";', regex=True)


def conexao_sem_token():
    # Com o técnico logado no painel (api-server), o RustDesk manda o access_token ao hbbs e passa a
    # exigir a troca de chaves TCP (secure_tcp). O hbbs OSS não faz essa troca e a conexão cai com
    # "Failed to secure tcp: deadline has elapsed". O hbbs OSS também não usa o token; então a conexão
    # sai sem ele, como acontece sem login. O token continua valendo para o painel (/api).
    substituir('src/client.rs',
               '        interface.update_received(false);\n'
               '        match Self::_start(peer, key, token, conn_type, interface.clone()).await {',
               '        interface.update_received(false);\n'
               '        // Capsula TI: hbbs OSS não faz secure_tcp nem usa o token do api-server.\n'
               '        let _ = token;\n'
               '        let token = "";\n'
               '        match Self::_start(peer, key, token, conn_type, interface.clone()).await {')


RETOMADA_RS = '''

/// Capsula TI: retomada da sessão depois da troca de usuário do Windows.
///
/// Na troca de usuário (ou logoff), o serviço encerra o processo `--server` da sessão antiga e
/// abre outro na nova. A conexão cai e o técnico reconecta sozinho, mas a autorização ficava só
/// na memória do processo encerrado: o cliente precisava aceitar de novo. Aqui, quando o serviço
/// manda fechar o processo, as sessões de controle remoto autorizadas vão para um arquivo na
/// pasta de configuração do serviço (só o sistema lê). O processo novo aceita sem novo aceite só
/// a mesma sessão (mesmo ID e nome do técnico e o identificador aleatório daquela sessão), uma
/// vez e em até 90 s. A forma de autorização original é mantida no log do painel.
#[cfg(target_os = "windows")]
mod capsulati_retomada {
    use super::{AuthConnType, ConnAuditPrimaryAuth, SessionKey, AUTHED_CONNS};
    use hbb_common::{config::Config, log};
    use std::collections::HashMap;
    use std::sync::Mutex;
    use std::time::{SystemTime, UNIX_EPOCH};

    const ARQUIVO: &str = "capsulati_retomada.json";
    const JANELA_S: u64 = 90;

    lazy_static::lazy_static! {
        static ref AUTORIZACOES: Mutex<HashMap<SessionKey, i64>> = Default::default();
    }

    fn agora() -> u64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0)
    }

    pub(super) fn lembrar(key: SessionKey, auth: ConnAuditPrimaryAuth) {
        AUTORIZACOES.lock().unwrap().insert(key, auth.as_i64());
    }

    pub(super) fn salvar() {
        let auths = AUTORIZACOES.lock().unwrap().clone();
        let lista: Vec<serde_json::Value> = AUTHED_CONNS
            .lock()
            .unwrap()
            .iter()
            .filter(|c| c.conn_type == AuthConnType::Remote)
            .filter_map(|c| {
                auths.get(&c.session_key).map(|auth| {
                    serde_json::json!({
                        "peer_id": c.session_key.peer_id,
                        "name": c.session_key.name,
                        "session_id": c.session_key.session_id,
                        "auth": auth,
                        "salvo_em": agora(),
                    })
                })
            })
            .collect();
        let caminho = Config::path(ARQUIVO);
        if lista.is_empty() {
            std::fs::remove_file(&caminho).ok();
            return;
        }
        let total = lista.len();
        match std::fs::write(&caminho, serde_json::Value::Array(lista).to_string()) {
            Ok(_) => log::info!("Capsula TI: {} sessão(ões) guardada(s) para retomada", total),
            Err(e) => log::error!("Capsula TI: falha ao guardar sessões para retomada: {}", e),
        }
    }

    pub(super) fn consumir(key: &SessionKey) -> Option<ConnAuditPrimaryAuth> {
        let caminho = Config::path(ARQUIVO);
        let texto = std::fs::read_to_string(&caminho).ok()?;
        let lista: Vec<serde_json::Value> = serde_json::from_str(&texto).unwrap_or_default();
        let t = agora();
        let mut achado = None;
        let mut resto = Vec::new();
        for e in lista {
            let salvo = e["salvo_em"].as_u64().unwrap_or(0);
            if salvo > t || t - salvo > JANELA_S {
                continue;
            }
            if achado.is_none()
                && e["peer_id"].as_str() == Some(key.peer_id.as_str())
                && e["name"].as_str() == Some(key.name.as_str())
                && e["session_id"].as_u64() == Some(key.session_id)
            {
                achado = e["auth"].as_i64();
                continue;
            }
            resto.push(e);
        }
        if resto.is_empty() {
            std::fs::remove_file(&caminho).ok();
        } else {
            std::fs::write(&caminho, serde_json::Value::Array(resto).to_string()).ok();
        }
        let auth = match achado? {
            1 => ConnAuditPrimaryAuth::Click,
            2 => ConnAuditPrimaryAuth::TemporaryPassword,
            3 => ConnAuditPrimaryAuth::PermanentPassword,
            _ => return None,
        };
        log::info!("Capsula TI: sessão retomada depois da troca de usuário");
        Some(auth)
    }
}

/// Capsula TI: chamado pelo IPC quando o serviço manda fechar o processo `--server`.
#[cfg(target_os = "windows")]
pub fn capsulati_retomada_salvar() {
    capsulati_retomada::salvar();
}
'''


def retomada_troca_usuario():
    # Só no Suporte (conexões de entrada): ver o comentário em RETOMADA_RS.
    conn = 'src/server/connection.rs'
    # 1. Guarda a forma de autorização de cada sessão de controle remoto autorizada.
    substituir(conn,
               '        self.normalize_conn_audit_auth_fields();\n'
               '        let mut audit = json!({"peer": ((&self.lr.my_id, &self.lr.my_name)), "type": conn_type});\n',
               '        self.normalize_conn_audit_auth_fields();\n'
               '        #[cfg(target_os = "windows")]\n'
               '        if auth_conn_type == AuthConnType::Remote {\n'
               '            capsulati_retomada::lembrar(self.session_key(), self.conn_audit_primary_auth);\n'
               '        }\n'
               '        let mut audit = json!({"peer": ((&self.lr.my_id, &self.lr.my_name)), "type": conn_type});\n')
    # 2. No login, a mesma sessão guardada entra sem novo aceite (antes de clique/senha).
    substituir(conn,
               '            if (password::approve_mode() == ApproveMode::Click && !allow_logon_screen_password)\n',
               '            #[cfg(target_os = "windows")]\n'
               '            if let Some(auth) = capsulati_retomada::consumir(&self.session_key()) {\n'
               '                self.set_conn_audit_primary_auth(auth);\n'
               '                self.trusted_device = None;\n'
               '                self.require_2fa.take();\n'
               '                if !self.send_logon_response_and_keep_alive().await {\n'
               '                    return false;\n'
               '                }\n'
               '                self.try_start_cm(lr.my_id.clone(), lr.my_name.clone(), self.authorized);\n'
               '                return true;\n'
               '            }\n'
               '            if (password::approve_mode() == ApproveMode::Click && !allow_logon_screen_password)\n')
    p = Path(conn)
    p.write_text(p.read_text(encoding='utf-8') + RETOMADA_RS, encoding='utf-8')
    print(f'  ✓ {conn} (módulo capsulati_retomada)')
    # 3. Ao receber o fechamento do serviço (troca de sessão), guarda as sessões antes de sair.
    substituir('src/ipc.rs',
               '            log::info!("Receive close message");\n'
               '            if EXIT_RECV_CLOSE.load(Ordering::SeqCst) {\n',
               '            log::info!("Receive close message");\n'
               '            if EXIT_RECV_CLOSE.load(Ordering::SeqCst) {\n'
               '                #[cfg(target_os = "windows")]\n'
               '                if is_server() {\n'
               '                    crate::server::capsulati_retomada_salvar();\n'
               '                }\n')


def metadados_windows(meta, app):
    nome, empresa = meta['nome_exibicao'], meta['empresa']
    copyright_ = f'Copyright (C) 2026 {empresa}. Baseado no RustDesk (AGPL-3.0).'
    rc = 'flutter/windows/runner/Runner.rc'
    trocas = [
        (r'VALUE "CompanyName", "[^"]*"', f'VALUE "CompanyName", "{empresa}"'),
        (r'VALUE "FileDescription", "[^"]*"', f'VALUE "FileDescription", "{meta["descricao"]}"'),
        (r'VALUE "InternalName", "[^"]*"', f'VALUE "InternalName", "{app}"'),
        (r'VALUE "LegalCopyright", "[^"]*"', f'VALUE "LegalCopyright", "{copyright_}"'),
        (r'VALUE "OriginalFilename", "[^"]*"', f'VALUE "OriginalFilename", "{app}.exe"'),
        (r'VALUE "ProductName", "[^"]*"', f'VALUE "ProductName", "{nome}"'),
    ]
    for antigo, novo in trocas:
        substituir(rc, antigo, novo, regex=True)
    # Cargo.toml: metadados da librustdesk.dll; libs/portable: do instalador .exe que o usuário baixa.
    for toml, arquivo in (('Cargo.toml', f'{app}.exe'), ('libs/portable/Cargo.toml', f'{app}-instalador.exe')):
        substituir(toml, r'^LegalCopyright = ".*"$', f'LegalCopyright = "{copyright_}"', regex=True)
        substituir(toml, r'^ProductName = ".*"$', f'ProductName = "{nome}"\nCompanyName = "{empresa}"', regex=True)
        substituir(toml, r'^FileDescription = ".*"$', f'FileDescription = "{meta["descricao"]}"', regex=True)
        substituir(toml, r'^OriginalFilename = ".*"$', f'OriginalFilename = "{arquivo}"', regex=True)


def metadados_macos(meta, app):
    plist = 'flutter/macos/Runner/Info.plist'
    substituir(plist, '<string>com.carriez.rustdesk</string>', f'<string>{meta["bundle_id"]}</string>')
    # Esquema de link (abre o app pelo painel): o RustDesk usa o nome do app em minúsculas.
    substituir(plist, '\t\t\t\t<string>rustdesk</string>', f'\t\t\t\t<string>{app.lower()}</string>')
    substituir('flutter/macos/Runner/Configs/AppInfo.xcconfig', r'^PRODUCT_COPYRIGHT = .*$',
               f'PRODUCT_COPYRIGHT = Copyright © 2026 {meta["empresa"]}. Baseado no RustDesk (AGPL-3.0).', regex=True)


def icones():
    for nome in ('icon.ico', 'icon.png', 'tray-icon.ico', '32x32.png', '64x64.png', '128x128.png',
                 '128x128@2x.png', 'mac-icon.png', 'mac-tray-light-x2.png', 'mac-tray-dark-x2.png'):
        copiar(f'marca/res/{nome}', f'res/{nome}')
    for nome in ('icon.png', 'icon.ico', 'icon.svg', 'logo.png', 'logo_light.png', 'logo_dark.png'):
        copiar(f'marca/assets/{nome}', f'flutter/assets/{nome}')
    copiar('marca/windows/app_icon.ico', 'flutter/windows/runner/resources/app_icon.ico')
    copiar('marca/macos/AppIcon.icns', 'flutter/macos/Runner/AppIcon.icns')


def exportar(meta, custom):
    """Variáveis para os passos seguintes do GitHub Actions."""
    valores = {
        'CAPSULA_APP': custom['app-name'],
        'CAPSULA_NOME': meta['nome_exibicao'],
        'CAPSULA_BUNDLE_ID': meta['bundle_id'],
        'CAPSULA_CONN_TYPE': custom.get('conn-type', ''),
        'CAPSULA_EMPRESA': meta['empresa'],
        'CAPSULA_EDICAO': meta['edicao'],
    }
    destino = os.environ.get('GITHUB_ENV')
    if destino:
        with open(destino, 'a', encoding='utf-8') as f:
            for k, v in valores.items():
                f.write(f'{k}={v}\n')
    for k, v in valores.items():
        print(f'  {k}={v}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--edicao', required=True, choices=['cliente', 'tecnico', 'rapido'])
    ap.add_argument('--plataforma', required=True, choices=['windows', 'macos', 'todas'])
    ap.add_argument('--host', default=os.environ.get('RUSTDESK_HOST', ''))
    ap.add_argument('--key', default=os.environ.get('RUSTDESK_KEY', ''))
    args = ap.parse_args()
    if not Path('src/common.rs').is_file() or not Path('libs/hbb_common/src/config.rs').is_file():
        falhar('Execute na raiz do código do RustDesk (com submódulos: libs/hbb_common).')
    if Path('src/capsulati_custom.json').exists():
        falhar('A marca já foi aplicada neste checkout. Use um checkout limpo.')
    meta, custom, host, key = carregar_edicao(args.edicao, args.host, args.key)
    print(f'Aplicando a edição {meta["nome_exibicao"]} ({custom["app-name"]}) — servidor {host}')
    config_embutida(custom)
    servidor_padrao(host, key)
    conexao_sem_token()
    if args.edicao == 'cliente':
        retomada_troca_usuario()
    if args.plataforma in ('windows', 'todas'):
        metadados_windows(meta, custom['app-name'])
    if args.plataforma in ('macos', 'todas'):
        metadados_macos(meta, custom['app-name'])
    icones()
    exportar(meta, custom)
    print('Marca aplicada.')


if __name__ == '__main__':
    main()
