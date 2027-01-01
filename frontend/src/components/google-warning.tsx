import { useUser } from "@/components/auth-gate";
import { APP_HOST } from "@/lib/site";
import { cn } from "@/lib/utils";

/** One of the two presses, on a page drawn only roughly: it is not Google's screen, and does not look like it. */
function Press({ n, words, short, label }: { n: number; words: string; short?: boolean; label: string }) {
  return (
    <li className="grid min-w-0 content-start gap-1.5 sm:row-span-2 sm:grid-rows-subgrid">
      <p>
        {n}. Press <strong className="[overflow-wrap:anywhere]">&ldquo;{words}&rdquo;</strong>
      </p>
      <div role="img" aria-label={label} className="grid min-h-24 content-between gap-3 rounded-lg border bg-background p-3">
        <span className="grid gap-1.5">
          <span className="h-1.5 w-2/3 rounded-full bg-foreground/20" />
          <span className="h-1.5 w-11/12 rounded-full bg-foreground/10" />
          {!short && <span className="h-1.5 w-1/2 rounded-full bg-foreground/10" />}
        </span>
        <span className="flex min-w-0 items-center justify-between gap-3">
          <span className={cn("min-w-0 rounded-md px-2 py-1 text-xs font-medium text-primary ring-2 ring-primary [overflow-wrap:anywhere]", !short && "underline underline-offset-2")}>
            {words}
          </span>
          {short && <span className="h-5 w-16 shrink rounded-md bg-foreground/10" />}
        </span>
      </div>
    </li>
  );
}

/** Before "Connect Gmail": why Google warns, what the app may do, and the two presses that lead on. */
export function GoogleWarning() {
  const owner = useUser()?.role === "owner";
  return (
    <div className="grid min-w-0 gap-3 rounded-lg border p-3 text-[0.8125rem]">
      <div className="grid gap-1.5">
        <p className="font-medium">Google will show a warning first</p>
        <p>It appears because Google has not reviewed this small private app.</p>
        <p>
          <strong>What ApplTrack can do:</strong> read your mail. <strong>What it cannot do:</strong> send, change or delete anything.
        </p>
        <p>
          First check the address at the top of your browser. It must be <strong className="[overflow-wrap:anywhere]">{APP_HOST}</strong>, and
          Google must name the same one. If it is different, or you are not sure, stop
          {owner ? "." : " and ask the person who invited you."}
        </p>
      </div>
      <ol className="grid min-w-0 gap-3 sm:grid-cols-2">
        <Press n={1} short words="Advanced" label="Drawing of the warning: a page with some text, and “Advanced” marked below it." />
        <Press
          n={2}
          words={`Go to ${APP_HOST} (unsafe)`}
          label={`Drawing of the same page after that press: more text, and the link “Go to ${APP_HOST} (unsafe)” marked below it.`}
        />
      </ol>
    </div>
  );
}
