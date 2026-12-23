// Private Apps Script API executable. This project has no sending function.
function createWeeklyDraft(mail, preview) {
  if (Session.getEffectiveUser().getEmail().toLowerCase() !== 'ben@a2b2.ai')
    throw new Error('Wrong Google account');
  if (!/^https:\/\/[a-f0-9]+\.a2b2-design-weekly\.pages\.dev\/?$/.test(mail.url) ||
      !/^(\[Test \d+\] )?Design Weekly Report · sprint \d+ & sprint plan$/.test(mail.subject))
    throw new Error('Unexpected report URL or subject');
  if (mail.subject.startsWith('[Test ') && (mail.to !== 'ben@a2b2.ai' || mail.cc))
    throw new Error('Test drafts must be addressed to Ben only');
  if (!mail.html.includes('href="' + mail.url + '"><img') || !mail.html.includes('src="cid:cover"'))
    throw new Error('Missing linked cover');
  if (!/^design-weekly-report-sprint-\d+\.md$/.test(mail.markdownName || ''))
    throw new Error('Unexpected Markdown attachment name');
  const bytes = UrlFetchApp.fetch(mail.url, {followRedirects: false}).getContent();
  const digest = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes)
    .map(b => (b & 255).toString(16).padStart(2, '0')).join('');
  if (digest !== mail.sha256) throw new Error('Report mismatch');
  const mdBytes = Utilities.base64Decode(mail.markdown || '');
  const mdDigest = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, mdBytes)
    .map(b => (b & 255).toString(16).padStart(2, '0')).join('');
  if (mdDigest !== mail.markdownSha256) throw new Error('Markdown attachment mismatch');
  const image = Utilities.base64Decode(mail.png);
  const options = {
    htmlBody: mail.html,
    inlineImages: {cover: Utilities.newBlob(image, 'image/png', 'email-cover.png')},
    attachments: [Utilities.newBlob(mdBytes, 'text/markdown', mail.markdownName)]
  };
  if (mail.cc) options.cc = mail.cc;
  if (preview === true) return {status:'verified', reportBytes:bytes.length, coverBytes:image.length, markdownBytes:mdBytes.length};
  if (preview !== false) throw new Error('Specify preview or draft');
  const lock = LockService.getUserLock();
  lock.waitLock(10000);
  try {
    const properties = PropertiesService.getUserProperties();
    const key = 'weekly:' + mail.subject;
    const saved = properties.getProperty(key);
    if (saved) return {status:'already-created', draftId:saved};
    const existing = GmailApp.getDrafts().find(d => d.getMessage().getSubject() === mail.subject);
    if (existing) return {status:'existing', draftId:existing.getId()};
    const draft = GmailApp.createDraft(mail.to, mail.subject, mail.text, options);
    properties.setProperty(key, draft.getId());
    return {status:'created', draftId:draft.getId(), messageId:draft.getMessageId()};
  } finally {
    lock.releaseLock();
  }
}
