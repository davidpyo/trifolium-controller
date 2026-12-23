import Link from "@mui/material/Link";
import { BUILD, releasedSiteUrl } from "../build";

/** What a prerelease console says about itself on every page, and the way back to the released one. */
export function PrereleaseNote({
  tag = BUILD.prerelease,
  siteUrl = BUILD.siteUrl,
}: {
  tag?: string;
  siteUrl?: string;
}) {
  return (
    <>
      <b>Prerelease console, {tag}.</b> For testing, and it may have faults.{" "}
      <Link href={releasedSiteUrl(siteUrl)} color="inherit">
        Open the released console
      </Link>
    </>
  );
}
