#!/bin/bash
set -euo pipefail

if [[ $# != 1 ]]; then
    echo "Usage: [FLIGHTS_DEVELOPMENT_TEAM=TEAM_ID] build.sh OUTPUT_DIRECTORY" >&2
    exit 2
fi
native_dir=$(cd "$(dirname "$0")" && pwd -P)
root=$(cd "$native_dir/../.." && pwd -P)
resources="$root/browser/safari"
output=$1
[[ ! -e "$output" ]] || { echo "Output already exists; choose a new directory." >&2; exit 1; }
mkdir -p "$(dirname "$output")"
output="$(cd "$(dirname "$output")" && pwd -P)/$(basename "$output")"
case "$output/" in "$root/"*) echo "Output must be outside the working tree." >&2; exit 1;; esac
[[ -f "$resources/manifest.json" ]] || { echo "Safari extension resources are missing." >&2; exit 1; }
version=$(awk '/^metadata:/{metadata=1; next} metadata && /^  version: /{print $2; exit} metadata && /^[^ ]/{exit}' "$root/skills/flights/SKILL.md")
[[ $version =~ ^([0-9]+\.[0-9]+\.[0-9]+)-dev\.([0-9]+)$ ]] || { echo "Unsupported Flights skill version: $version" >&2; exit 1; }
marketing=${BASH_REMATCH[1]}
iteration=${BASH_REMATCH[2]}
manifest_version=$(/usr/bin/plutil -extract version raw -o - "$resources/manifest.json")
[[ $manifest_version == "$marketing.$iteration" ]] || { echo "Safari manifest version does not match skill version $version." >&2; exit 1; }
revision=$(git -C "$root" rev-parse --verify HEAD)
# Hash tracked and untracked working-tree content, not just HEAD. Output is
# required outside the tree so building cannot change the identity it records.
tree_hash=$(cd "$root" && git ls-files -z --cached --others --exclude-standard | LC_ALL=C sort -z | while IFS= read -r -d '' path; do
    if [[ -f "$path" ]]; then printf '%s\0' "$path"; shasum -a 256 < "$path"; else printf 'missing:%s\0' "$path"; fi
done | shasum -a 256 | awk '{print $1}')
team=${FLIGHTS_DEVELOPMENT_TEAM:-}
[[ -z $team || $team =~ ^[A-Z0-9]{10}$ ]] || { echo "FLIGHTS_DEVELOPMENT_TEAM must be a 10-character Apple team ID." >&2; exit 1; }
mkdir "$output"
xcrun safari-web-extension-packager "$resources" --project-location "$output/project" --app-name Flights --bundle-identifier com.flights.concierge --swift --macos-only --copy-resources --no-open --no-prompt
project="$output/project/Flights"
# Some packager versions ignore --bundle-identifier for the containing app.
# Its identifier must be the prefix of the generated extension identifier.
for settings in "$project/Flights.xcodeproj/project.xcproj" "$project/Flights.xcodeproj/project.pbxproj"; do
    if [[ -f "$settings" ]]; then
        perl -pi -e 's/com\.flights\.Flights/com.flights.concierge/g' "$settings"
    fi
done
cp "$native_dir/SafariWebExtensionHandler.swift" "$project/Flights Extension/SafariWebExtensionHandler.swift"
cp "$native_dir/app/AppDelegate.swift" "$project/Flights/AppDelegate.swift"
# The generated app is only an identity and activation guide; it never opens
# Safari preferences or changes extension permissions by itself.
cat > "$project/Flights/Resources/Base.lproj/Main.html" <<EOF
<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Flights</title></head><body>
<style>body{font:14px -apple-system,sans-serif;padding:1rem;overflow-wrap:anywhere;color-scheme:light dark}html{color-scheme:light dark}</style>
<h1>Flights</h1><p id="state">Safari extension status unknown.</p>
<script>function show(enabled) { document.getElementById('state').textContent = enabled ? 'Enabled. Open Flights on the airline tab in Safari.' : 'Not enabled in Safari.'; }</script>
<p>Version: $version</p><p>Git HEAD: $revision</p><p>Working tree SHA-256: $tree_hash</p>
<p>Enable Flights in Safari Settings &gt; Extensions. In the Flights toolbar menu, choose the airlines you want to use. You can turn each one off there.</p>
<p>Site access opens a search page. Optional account matching compares a protected local reference. Flights cannot purchase tickets. Removing Flights does not require clearing your Safari profile or passwords.</p>
</body></html>
EOF
signing=(CODE_SIGN_STYLE=Manual CODE_SIGN_IDENTITY=- DEVELOPMENT_TEAM=)
if [[ -n $team ]]; then
    group="$team.com.flights.concierge"
    entitlements="$project/Flights.entitlements"
    plutil -create xml1 "$entitlements"
    plutil -insert 'com\.apple\.security\.application-groups' -json "[\"$group\"]" "$entitlements"
    for target in 'Flights' 'Flights Extension'; do
        plutil -insert FlightsAppGroup -string "$group" "$project/$target/Info.plist"
        plutil -insert FlightsBuild -string "$revision:$tree_hash" "$project/$target/Info.plist"
        plutil -insert FlightsVersion -string "$version" "$project/$target/Info.plist"
    done
    signing=(CODE_SIGN_STYLE=Automatic "DEVELOPMENT_TEAM=$team" "CODE_SIGN_ENTITLEMENTS=$entitlements")
fi
for target in "Flights/AppDelegate.swift" "Flights Extension/SafariWebExtensionHandler.swift"; do
    cat "$native_dir/Bridge.swift" "$native_dir/SiteAccess.swift" "$native_dir/AccountMatch.swift" >> "$project/$target"
done
xcodebuild -project "$project/Flights.xcodeproj" -scheme Flights -configuration Release -derivedDataPath "$output/DerivedData" "MARKETING_VERSION=$marketing" "CURRENT_PROJECT_VERSION=$iteration" "INFOPLIST_KEY_FlightsVersion=$version" "INFOPLIST_KEY_FlightsRevision=$revision" "INFOPLIST_KEY_FlightsWorkingTreeSHA256=$tree_hash" "${signing[@]}" build
printf 'Built: %s\n' "$output/DerivedData/Build/Products/Release/Flights.app"
