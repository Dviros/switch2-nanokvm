// Text in the picture on stdin, found by macOS Vision. Run: osascript -l JavaScript ocr.js < FILE
// One line for each piece: x, y, width, height (0 to 1, from the top left), confidence, text.
ObjC.import('Vision');

function run() {
  const picture = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
  const request = $.VNRecognizeTextRequest.alloc.init;
  request.recognitionLevel = 0;              // accurate
  request.usesLanguageCorrection = false;    // file names and numbers are not words
  request.automaticallyDetectsLanguage = false;
  request.recognitionLanguages = $(['en-US']);
  const handler = $.VNImageRequestHandler.alloc.initWithDataOptions(picture, $());
  if (!handler.performRequestsError($([request]), null)) throw new Error('Vision cannot read this picture');
  const lines = [];
  for (let i = 0; i < request.results.count; i++) {
    const found = request.results.objectAtIndex(i), box = found.boundingBox;
    const best = found.topCandidates(1).objectAtIndex(0);
    lines.push([box.origin.x, 1 - box.origin.y - box.size.height, box.size.width, box.size.height,
                best.confidence, ObjC.unwrap(best.string)].join('\t'));
  }
  return lines.join('\n');
}
