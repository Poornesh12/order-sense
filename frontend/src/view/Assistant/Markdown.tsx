import { Box } from '@mui/material';
import { keyframes } from '@mui/material/styles';
import ReactMarkdown from 'react-markdown';
import rehypeSanitize from 'rehype-sanitize';
import remarkGfm from 'remark-gfm';

const blink = keyframes`50% { opacity: 0 }`;

/** A blinking block cursor after the last line of text, while an answer streams in. */
const caretSx = {
  '& > :last-child:not(ul):not(ol)::after, & > :is(ul, ol):last-child > li:last-child::after': {
    content: '""',
    display: 'inline-block',
    width: 7,
    height: 14,
    ml: '3px',
    verticalAlign: '-2px',
    borderRadius: '1px',
    bgcolor: 'text.secondary',
    animation: `${blink} 1s steps(1) infinite`,
  },
};

/** Model output is untrusted: GitHub-flavoured Markdown, sanitised, links open in a new tab. */
export default function Markdown({ text, caret = false }: { text: string; caret?: boolean }) {
  return (
    <Box
      data-streaming={caret || undefined}
      sx={{
        ...(caret ? caretSx : {}),
        fontSize: 14.5,
        lineHeight: 1.55,
        wordBreak: 'break-word',
        '& p': { my: 0.75 },
        '& p:first-of-type': { mt: 0 },
        '& p:last-of-type': { mb: 0 },
        '& ul, & ol': { my: 0.75, pl: 2.5 },
        '& li': { my: 0.25 },
        '& code': { fontSize: 13, px: 0.5, borderRadius: 1, bgcolor: 'action.hover' },
        '& table': { borderCollapse: 'collapse', my: 1, fontSize: 13.5 },
        '& th, & td': { border: 1, borderColor: 'divider', px: 1, py: 0.5, textAlign: 'left' },
        '& a': { color: 'secondary.light' },
      }}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        components={{ a: (props) => <a {...props} target="_blank" rel="noreferrer noopener" /> }}
      >
        {text}
      </ReactMarkdown>
    </Box>
  );
}
