# /// script
# requires-python = ">=3.10"
# dependencies = ["google-auth-oauthlib>=1.2,<2", "keyring>=25,<27"]
# ///
"""Write only reviewed weekly drafts. Never send. Run in the report directory."""
import argparse
import base64
import json
import re
import secrets
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import getaddresses
from pathlib import Path


BASE = 'https://gmail.googleapis.com/gmail/v1/users/me/'


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def addresses(msg, field):
    return [email.lower() for _, email in getaddresses(msg.get_all(field, [])) if email]


def parts(msg):
    leaves = [p for p in msg.walk() if not p.is_multipart()]
    # Gmail web can relabel the unchanged .md attachment on autosave.
    result = {('text/markdown' if p.get_content_type() == 'text/x-markdown' else p.get_content_type()): p for p in leaves}
    require(len(result) == len(leaves) and
            {'text/plain','text/html','text/markdown'} <= result.keys() <=
            {'text/plain','text/html','text/markdown','image/png'}, 'Unexpected MIME parts')
    return result


def build(source, png, md, name):
    # Gmail web can drop a CID-only image on autosave. Match both identifiers.
    cid = 'ii_' + secrets.token_hex(6)
    data = parts(source)
    html = data['text/html'].get_content()
    require(html.count('<img ') == 1, 'Expected one cover')
    html = re.sub(r' data-surl="[^"]*"', '', html)
    html, count = re.subn(r'(<img [^>]*?\bsrc=")[^"]+"', rf'\g<1>cid:{cid}"', html)
    require(count == 1, 'Missing cover image source')
    msg = EmailMessage(policy=policy.SMTP)
    if source['X-Unsent']:
        msg['X-Unsent'] = source['X-Unsent']
    for h in ['Subject','To','Cc','From','Reply-To','In-Reply-To','References']:
        if source[h]:
            msg[h] = str(source[h])
    alt = EmailMessage(policy=policy.SMTP)
    alt.set_content(data['text/plain'].get_content())
    alt.add_alternative(html, subtype='html')
    msg.make_related()
    msg.attach(alt)
    msg.add_related(png, 'image', 'png', cid=f'<{cid}>', disposition='inline',
                    filename='email-cover.png', headers=[f'X-Attachment-Id: {cid}'])
    msg.add_attachment(md, maintype='text', subtype='markdown', filename=name)
    return msg


def validate(msg, expected, png, md, name, url):
    require(str(msg['Subject']) == str(expected['Subject']), 'Subject mismatch')
    for h in ['to','cc','bcc','reply-to']:
        require(addresses(msg,h) == addresses(expected,h), f'Check {h}')
    data = parts(msg)
    image = data.get('image/png')
    require(image is not None and image.get_payload(decode=True) == png, 'Cover missing or changed')
    cid = image.get('X-Attachment-Id','')
    require(cid and image['Content-ID'] == f'<{cid}>', 'Missing or mismatched attachment ID')
    html = data['text/html'].get_content()
    require('width="600"' in html and 'role="presentation"' in html and 'Read report' in html and
            html.count('<img ') == 1 and html.count(f'href="{url}"') == 2 and
            re.search(r'<a [^>]*href="' + re.escape(url) + r'"[^>]*>\s*<img [^>]*src="cid:' +
                      re.escape(cid) + r'"[^>]*>\s*</a>', html) and
            url in data['text/plain'].get_content(), 'Broken report links')
    attach = data['text/markdown']
    require(attach.get_filename() == name and attach.get_payload(decode=True) == md,
            'Markdown missing or changed')


def main():
    from remote_draft import AuthorizedSession, Credentials, Keyring, ROOT, SERVICE, TOKEN_URI, USER

    parser = argparse.ArgumentParser()
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--create', action='store_true')
    action.add_argument('--update', metavar='DRAFT_ID')
    action.add_argument('--verify', metavar='DRAFT_ID')
    parser.add_argument('--expected-message')
    parser.add_argument('--cover-only', action='store_true')
    args = parser.parse_args()
    require(bool(args.update) == bool(args.expected_message), 'An update requires --expected-message')
    require(not args.cover_only or args.update, '--cover-only requires --update')
    expected = message_from_bytes(Path('email-draft.eml').read_bytes(), policy=policy.default)
    subject = str(expected['Subject'])
    match = re.fullmatch(r'(\[Test [1-9]\d*\] )?Design Weekly Report · sprint (\d+) & sprint plan', subject)
    require(match and not addresses(expected,'bcc'), 'Check subject and Bcc')
    cfg = json.loads(Path('delivery.json').read_text())
    to, cc = ([USER], []) if match[1] else (cfg['to'], cfg['cc'])
    require(addresses(expected,'to') == to and addresses(expected,'cc') == cc, 'Check recipients')
    name = f'design-weekly-report-sprint-{match[2]}.md'
    png, md = Path('email-cover.png').read_bytes(), Path('report.md').read_bytes()
    url = Path('deployment-url.txt').read_text().strip()
    require(re.fullmatch(r'https://[a-f0-9]+\.a2b2-design-weekly\.pages\.dev/?',url), 'Check deployment URL')
    client = json.loads((ROOT / 'client.json').read_text())['installed']
    token = Keyring().get_password(SERVICE, USER)
    require(token, 'Missing weekly OAuth grant')
    session = AuthorizedSession(Credentials(None, refresh_token=token, token_uri=TOKEN_URI,
                                client_id=client['client_id'], client_secret=client['client_secret']))

    def call(path, method='GET', **kwargs):
        r = session.request(method, BASE+path, timeout=40, allow_redirects=False, **kwargs)
        require(r.status_code == 200, f'Gmail HTTP {r.status_code}. Check draft state before retrying.')
        return r.json()

    def read(draft_id):
        require(re.fullmatch(r'[\w-]+',draft_id), 'Invalid draft ID')
        doc = call('drafts/'+draft_id, params={'format':'raw'})
        current = doc['message']
        require(doc['id'] == draft_id and 'DRAFT' in current['labelIds'], 'Not the selected draft')
        return current, message_from_bytes(base64.urlsafe_b64decode(current['raw']+'==='), policy=policy.default)

    require(call('profile')['emailAddress'].lower() == USER, 'Wrong Gmail account')
    draft_id = args.verify or args.update
    if not args.verify:
        require(not addresses(expected, 'from') or addresses(expected, 'from') == [USER], 'Check sender')
        require(parts(expected)['text/markdown'].get_payload(decode=True) == md and
                parts(expected)['image/png'].get_payload(decode=True) == png, 'Reconcile the local package')
        hits = call('messages', params={'q':f'in:anywhere {{in:drafts in:sent}} subject:"{subject}"'})
        require(not hits.get('nextPageToken'), 'Review additional search results')
        exact = []
        for hit in hits.get('messages', []):
            meta = call('messages/'+hit['id'], params={'format':'metadata','metadataHeaders':'Subject'})
            if any(h['name'].lower()=='subject' and h['value']==subject for h in meta['payload']['headers']):
                exact.append(hit['id'])
        require(exact == ([args.expected_message] if args.update else []), 'Check drafts and sent mail')
        source, message = expected, {}
        if args.update:
            current, original = read(draft_id)
            require(current['id'] == args.expected_message and str(original['Subject']) == subject,
                    'Stale draft. Reconcile the latest version first.')
            for h in ['to','cc','bcc','reply-to','from']:
                require(addresses(original,h) == addresses(expected,h) or
                        (h == 'from' and addresses(original,h) == [USER]), 'Header changed: '+h)
            old = parts(original)
            if args.cover_only:
                require(old['text/markdown'].get_payload(decode=True) == md, 'Markdown was edited')
                source = original
            message['threadId'] = current['threadId']
        out = build(source, png, md, name)
        validate(out, expected, png, md, name, url)
        del out['X-Unsent']
        message['raw'] = base64.urlsafe_b64encode(out.as_bytes()).decode()
        result = call('drafts/'+draft_id if draft_id else 'drafts',
                      'PUT' if draft_id else 'POST', json={'message':message})
        require(not draft_id or draft_id == result['id'], 'Unexpected draft ID')
        draft_id = result['id']
        print('Saved draft', draft_id, result['message']['id'], flush=True)
    saved, msg = read(draft_id)
    if not args.verify:
        require(saved['id'] == result['message']['id'], 'Draft changed after write. Reconcile before retrying.')
    if args.update:
        require(saved['threadId'] == current['threadId'], 'Thread changed')
    validate(msg, expected, png, md, name, url)
    print('Verified',draft_id,saved['id'],saved['threadId'],len(png),len(md))


if __name__ == '__main__':
    from remote_draft import RefreshError, RequestException

    try:
        main()
    except (RefreshError, RequestException):
        raise SystemExit('Google request failed. Recheck the draft before retrying.')
