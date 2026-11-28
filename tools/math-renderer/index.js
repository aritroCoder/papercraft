// This bundle runs in an isolated V8 context. It has no network, filesystem, or Node APIs.
import {mathjax} from 'mathjax-full/js/mathjax.js';
import {TeX} from 'mathjax-full/js/input/tex.js';
import {SVG} from 'mathjax-full/js/output/svg.js';
import {liteAdaptor} from 'mathjax-full/js/adaptors/liteAdaptor.js';
import {RegisterHTMLHandler} from 'mathjax-full/js/handlers/html.js';
import 'mathjax-full/js/input/tex/base/BaseConfiguration.js';
import 'mathjax-full/js/input/tex/ams/AmsConfiguration.js';
import 'mathjax-full/js/input/tex/newcommand/NewcommandConfiguration.js';
import 'mathjax-full/js/input/tex/configmacros/ConfigMacrosConfiguration.js';
import 'mathjax-full/js/input/tex/boldsymbol/BoldsymbolConfiguration.js';
import 'mathjax-full/js/input/tex/mathtools/MathtoolsConfiguration.js';
import 'mathjax-full/js/input/tex/cancel/CancelConfiguration.js';
import 'mathjax-full/js/input/tex/color/ColorConfiguration.js';
import 'mathjax-full/js/input/tex/bbox/BboxConfiguration.js';
import 'mathjax-full/js/input/tex/textmacros/TextMacrosConfiguration.js';
import 'mathjax-full/js/input/tex/verb/VerbConfiguration.js';
import 'mathjax-full/js/input/tex/cases/CasesConfiguration.js';
import 'mathjax-full/js/input/tex/physics/PhysicsConfiguration.js';

const adaptor = liteAdaptor();
RegisterHTMLHandler(adaptor);
const output = new SVG({fontCache: 'none'});
export function render(source, display) {
  // A fresh TeX parser prevents macro definitions and labels leaking between messages.
  const input = new TeX({
    packages: ['base', 'ams', 'newcommand', 'configmacros', 'boldsymbol', 'mathtools', 'cancel',
               'color', 'bbox', 'textmacros', 'verb', 'cases', 'physics'],
    // Common macros from LaTeX packages MathJax 3 lacks (stmaryrd, bm, dsfont, bbm).
    macros: {
      llbracket: '\\mathopen{[\\mkern-3mu[}', rrbracket: '\\mathclose{]\\mkern-3mu]}',
      bm: ['\\boldsymbol{#1}', 1], mathds: ['\\mathbb{#1}', 1], mathbbm: ['\\mathbb{#1}', 1],
      argmax: '\\operatorname*{arg\\,max}', argmin: '\\operatorname*{arg\\,min}',
    },
    maxBuffer: 16384, maxMacros: 1000,
    formatError: (_jax, error) => { throw Error(error.message); },
  });
  // Qt needs intrinsic SVG geometry, not CSS-dependent percentage-width labelled tables.
  // Preserve equation tags as the final cell of a normal MathML row.
  input.postFilters.add(({data}) => {
    data.root.walkTree(node => {
      if (node.kind !== 'mlabeledtr') return;
      const parent = node.parent;
      const label = node.childNodes[0];
      label.attributes.set('columnalign', 'right');
      const row = input.mmlFactory.create('mtr', {}, [...node.childNodes.slice(1), label]);
      parent.replaceChild(row, node);
      parent.attributes.set('columnspacing', '1em');
    });
  });
  const document = mathjax.document('', {InputJax: input, OutputJax: output});
  const node = document.convert(source, {display, em: 16, ex: 8, containerWidth: 640});
  const svg = adaptor.tags(node, 'svg')[0];
  // MathJax's browser stylesheet supplies these table rules. Inline them so Qt's
  // SVG painter produces the same grid/frame without a CSS layout engine.
  for (const node of [...adaptor.tags(svg, 'line'), ...adaptor.tags(svg, 'rect')]) {
    if (adaptor.hasAttribute(node, 'data-line') || adaptor.hasAttribute(node, 'data-frame')) {
      adaptor.setAttribute(node, 'stroke-width', '70');
      adaptor.setAttribute(node, 'fill', 'none');
      const style = adaptor.getAttribute(node, 'class');
      if (style === 'mjx-dashed') adaptor.setAttribute(node, 'stroke-dasharray', '140');
      if (style === 'mjx-dotted') {
        adaptor.setAttribute(node, 'stroke-linecap', 'round');
        adaptor.setAttribute(node, 'stroke-dasharray', '0,140');
      }
    }
  }
  return adaptor.outerHTML(svg);
}
