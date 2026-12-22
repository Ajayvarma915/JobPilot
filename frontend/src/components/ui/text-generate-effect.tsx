// From Aceternity UI (text-generate-effect), copied into the project as that library intends. https://ui.aceternity.com
import { useEffect } from "react";
import { motion, stagger, useAnimate } from "motion/react";
import { cn } from "../../lib/cn";

export const TextGenerateEffect = ({
  words,
  className,
  filter = true,
  duration = 0.5,
  staggerSeconds = 0.2,
}: {
  words: string;
  className?: string;
  filter?: boolean;
  duration?: number;
  staggerSeconds?: number;
}) => {
  const [scope, animate] = useAnimate();
  const wordsArray = words.split(" ");
  useEffect(() => {
    animate(
      "span",
      {
        opacity: 1,
        filter: filter ? "blur(0px)" : "none",
      },
      {
        duration: duration ? duration : 1,
        delay: stagger(staggerSeconds),
      }
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [words, staggerSeconds]);

  const renderWords = () => {
    return (
      <motion.div ref={scope}>
        {wordsArray.map((word, idx) => {
          return (
            <motion.span
              key={word + idx}
              className="text-white opacity-0"
              style={{
                filter: filter ? "blur(10px)" : "none",
              }}
            >
              {word}{" "}
            </motion.span>
          );
        })}
      </motion.div>
    );
  };

  return (
    <div className={cn("font-bold", className)}>
      <div className="mt-1">
        <div className="text-2xl leading-snug tracking-tight text-white">
          {renderWords()}
        </div>
      </div>
    </div>
  );
};
