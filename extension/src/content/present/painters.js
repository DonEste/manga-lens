// How the translated image is drawn inside a SiblingView's closed shadow root. A "painter" has three functions:
//   create(entry)                 the element that shows the image
//   read(computedStyle)           the style values it needs from the original (called while only READING the page)
//   place(inner, box, paint, entry) writes them; `box` = {width, height, content:{left, top, width, height}}
//
// contentPainter: for elements whose picture is their content (<img>, and later <video poster>): fills the content box
// with the same object-fit/object-position. backgroundPainter: for CSS background images: same size/position/repeat.
(function (root) {
  'use strict';
  const ML = root.__mangaLens;
  if (!ML) throw new Error('manga-lens: content/wiring.js must be loaded first (see background/content-files.js)');
  const { provide } = ML;

  const px = (v) => `${v}px`;

  const contentPainter = {
    create(entry) {
      const img = document.createElement('img');
      img.alt = '';
      img.decoding = 'sync';
      img.src = entry.url;
      return img;
    },
    read: (cs) => ({ objectFit: cs.objectFit, objectPosition: cs.objectPosition }),
    place(inner, box, paint) {
      const c = box.content;
      Object.assign(inner.style, { left: px(c.left), top: px(c.top), width: px(c.width), height: px(c.height) });
      inner.style.objectFit = paint.objectFit;
      inner.style.objectPosition = paint.objectPosition;
    },
  };

  const BACKGROUND_PROPS = ['background-size', 'background-position', 'background-repeat', 'background-origin', 'background-clip'];

  const backgroundPainter = {
    create: () => document.createElement('div'),
    read: (cs) => BACKGROUND_PROPS.map((p) => [p, cs.getPropertyValue(p)]),
    place(inner, box, paint, entry) {
      Object.assign(inner.style, { left: '0px', top: '0px', width: px(box.width), height: px(box.height) });
      inner.style.backgroundImage = `url("${entry.url}")`;
      for (const [p, v] of paint) inner.style.setProperty(p, v);
      inner.style.backgroundColor = 'transparent';
    },
  };

  provide('present/painters.js', { painters: Object.freeze({ content: contentPainter, background: backgroundPainter }) });
})(globalThis);
