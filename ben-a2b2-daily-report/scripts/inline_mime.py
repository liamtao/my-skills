"""Build and verify Gmail inline screenshots without network access."""
import re
import secrets
from email import policy
from email.message import EmailMessage


def build(plain, html, images):
    """images maps each cid placeholder to a screenshot Path shared by both versions."""
    msg = EmailMessage(policy=policy.SMTP)
    msg.make_related()
    alt = EmailMessage(policy=policy.SMTP)
    msg.attach(alt)
    alt.set_content(plain)
    for key, path in images.items():
        ref = f'src="cid:{key}"'
        if html.count(ref) != 2:
            raise ValueError(f'Expected both language references for {key}')
        cid = 'ii_' + secrets.token_hex(6)
        html = html.replace(ref, f'src="cid:{cid}"')
        subtype = {'.png': 'png', '.jpg': 'jpeg', '.jpeg': 'jpeg'}[path.suffix.lower()]
        msg.add_related(path.read_bytes(), 'image', subtype, cid=f'<{cid}>',
                        disposition='inline', filename=path.name,
                        headers=[f'X-Attachment-Id: {cid}'])
    alt.add_alternative(html, subtype='html')
    return msg


def verify(msg, images):
    """Compare each screenshot with the saved MIME part and both HTML references."""
    html = msg.get_body(('html',)).get_content()
    refs = re.findall(r'<img\b[^>]*\bsrc="cid:([^"]+)"', html, re.I)
    if len(refs) != 2 * len(images) or len(re.findall(r'<img\b', html, re.I)) != len(refs):
        raise ValueError('Unexpected image count or source')
    if len(set(refs)) != len(images) or refs[:len(images)] != refs[len(images):]:
        raise ValueError('Different screenshots in the two languages')
    for cid, path in zip(refs, images.values()):
        parts = [p for p in msg.walk() if p.get('Content-ID') == f'<{cid}>']
        if len(parts) != 1 or parts[0].get('X-Attachment-Id') != cid or not cid.startswith('ii_'):
            raise ValueError('Missing or mismatched Gmail inline image identifiers')
        # Gmail web may relabel the same CID-linked part as attachment on save.
        if parts[0].get_payload(decode=True) != path.read_bytes():
            raise ValueError('Missing or changed screenshot')
    return html

