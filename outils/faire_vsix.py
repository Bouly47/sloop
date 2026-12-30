"""Fabrique Sloop-<version>.vsix (un fichier zip au format attendu par Visual Studio Code), sans npm."""
import json, os, re, shutil, sys, tempfile, zipfile, html
# Utilisation : python faire_vsix.py <dossier de l'extension> <dossier de sortie> [sloop.py]
# Avec sloop.py, ce fichier est mis dans l'extension et son numéro de version devient celui de l'extension.
src = sys.argv[1]; dest_dir = sys.argv[2]
if len(sys.argv) > 3:
    tmp = tempfile.mkdtemp()
    shutil.copytree(src, os.path.join(tmp, "x"), ignore=shutil.ignore_patterns("sloop.py", "__pycache__"))
    src = os.path.join(tmp, "x")
    shutil.copy(sys.argv[3], os.path.join(src, "sloop.py"))
    v = re.search(r'^VERSION = "([^"]+)"', open(sys.argv[3], encoding="utf-8").read(), re.M).group(1)
    pj = json.load(open(os.path.join(src, "package.json"), encoding="utf-8")); pj["version"] = v
    json.dump(pj, open(os.path.join(src, "package.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
pk = json.load(open(os.path.join(src, "package.json"), encoding="utf-8"))
nls = json.load(open(os.path.join(src, "package.nls.json"), encoding="utf-8"))
ver = pk["version"]
fichiers = []
for racine, _, noms in os.walk(src):
    for n in noms:
        p = os.path.join(racine, n); r = os.path.relpath(p, src).replace(os.sep, "/")
        if "__pycache__" in r or r.startswith("."): continue
        fichiers.append(r)
types = {".json": "application/json", ".js": "application/javascript", ".md": "text/markdown", ".png": "image/png",
         ".svg": "image/svg+xml", ".py": "text/x-python", ".txt": "text/plain", ".vsixmanifest": "text/xml"}
ext = sorted({os.path.splitext(f)[1] for f in fichiers} | {".vsixmanifest"})
ct = '<?xml version="1.0" encoding="utf-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' + \
     "".join('<Default Extension="%s" ContentType="%s"/>' % (e, types.get(e, "application/octet-stream")) for e in ext) + "</Types>"
desc = html.escape(nls["description"])
man = f'''<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="{pk['name']}" Version="{ver}" Publisher="{pk['publisher']}" />
    <DisplayName>{html.escape(pk['displayName'])}</DisplayName>
    <Description xml:space="preserve">{desc}</Description>
    <Tags>{",".join(pk.get("keywords", []))}</Tags>
    <Categories>{",".join(pk.get("categories", []))}</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{pk['engines']['vscode']}" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />
      <Property Id="Microsoft.VisualStudio.Code.LocalizedLanguages" Value="" />
      <Property Id="Microsoft.VisualStudio.Services.Links.Source" Value="{pk['repository']['url']}" />
      <Property Id="Microsoft.VisualStudio.Services.Links.Getstarted" Value="{pk['repository']['url']}" />
      <Property Id="Microsoft.VisualStudio.Services.Links.GitHub" Value="{pk['repository']['url']}" />
      <Property Id="Microsoft.VisualStudio.Services.GitHubFlavoredMarkdown" Value="true" />
      <Property Id="Microsoft.VisualStudio.Services.Content.Pricing" Value="Free"/>
    </Properties>
    <License>extension/LICENCE.txt</License>
    <Icon>extension/media/icon.png</Icon>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code"/>
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Changelog" Path="extension/CHANGELOG.md" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.License" Path="extension/LICENCE.txt" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Icons.Default" Path="extension/media/icon.png" Addressable="true" />
  </Assets>
</PackageManifest>
'''
sortie = os.path.join(dest_dir, "Sloop-%s.vsix" % ver)
with zipfile.ZipFile(sortie, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("[Content_Types].xml", ct)
    z.writestr("extension.vsixmanifest", man)
    for f in sorted(fichiers):
        z.write(os.path.join(src, f), "extension/" + f)
print(sortie)
