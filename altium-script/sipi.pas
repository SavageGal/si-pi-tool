{ Checks the open board with sipi and marks the problems on it.

  CheckBoard     opens the board in sipi.exe, which checks it
  ShowProblems   draws a circle and a label at every problem sipi found
  ClearProblems  takes them away again

  The marks go on an empty mechanical layer that is then named "sipi". Nothing
  else on the board is changed. Do not draw on that layer yourself, because
  arcs and texts on it are taken away with the marks. }

Const
    cLayerName = 'sipi';
    cLayers    = 16;    { every version of Altium has these }
    cRadius    = 1;     { mm }
    cLine      = 0.15;  { mm }
    cText      = 0.8;   { mm }

Function DataFile(Name : String) : String;
Begin
    Result := SpecialFolder_AltiumApplicationData;
    If Copy(Result, Length(Result), 1) <> '\' Then Result := Result + '\';
    Result := Result + Name;
End;

{ The text before the next tab, which is taken off Line. }
Function NextField(Var Line : String) : String;
Var
    P : Integer;
Begin
    P := Pos(#9, Line);
    If P = 0 Then P := Length(Line) + 1;
    Result := Copy(Line, 1, P - 1);
    Line := Copy(Line, P + 1, Length(Line));
End;

{ Where sipi.exe is. It asks once and remembers the answer. }
Function ProgramFile(Dummy : Integer) : String;
Var
    Lines  : TStringList;
    Dialog : TOpenDialog;
Begin
    Result := '';
    Lines := TStringList.Create;
    Try
        If FileExists(DataFile('sipi-program.txt')) Then
        Begin
            Lines.LoadFromFile(DataFile('sipi-program.txt'));
            If Lines.Count > 0 Then Result := Lines[0];
        End;
        If (Result <> '') And FileExists(Result) Then Exit;
        Result := '';
        Dialog := TOpenDialog.Create(Application);
        Dialog.Title := 'Where is sipi.exe?';
        Dialog.Filter := 'sipi (sipi*.exe)|sipi*.exe';
        If Dialog.Execute Then
        Begin
            Result := Dialog.FileName;
            Lines.Clear;
            Lines.Add(Result);
            Lines.SaveToFile(DataFile('sipi-program.txt'));
        End;
    Finally
        Lines.Free;
    End;
End;

{ The number of the mechanical layer named sipi, or 0. }
Function FindLayer(Board : IPCB_Board) : Integer;
Var
    I : Integer;
Begin
    Result := 0;
    For I := 1 To cLayers Do
        If Board.LayerStack_V7.LayerObject_V7[ILayer.MechanicalLayer(I)].Name = cLayerName Then
        Begin
            Result := I;
            Exit;
        End;
End;

{ What is on a mechanical layer. Parts of components are left out unless All is set. }
Function ThingsOn(Board : IPCB_Board; Number : Integer; All : Boolean) : TInterfaceList;
Var
    Iterator : IPCB_BoardIterator;
    Prim     : IPCB_Primitive;
Begin
    Result := TInterfaceList.Create;
    Iterator := Board.BoardIterator_Create;
    Try
        If All Then Iterator.SetState_FilterAll
        Else Iterator.AddFilter_ObjectSet(MkSet(eArcObject, eTextObject));
        Iterator.AddFilter_IPCB_LayerSet(LayerSetUtils.Factory(ILayer.MechanicalLayer(Number)));
        Iterator.AddFilter_Method(eProcessAll);
        Prim := Iterator.FirstPCBObject;
        While Prim <> Nil Do
        Begin
            { Compared again, so that a filter that does not work can never cost anyone their drawing. }
            If (Prim.Layer = ILayer.MechanicalLayer(Number)) And (All Or Not Prim.InComponent) Then Result.Add(Prim);
            Prim := Iterator.NextPCBObject;
        End;
    Finally
        Board.BoardIterator_Destroy(Iterator);
    End;
End;

{ The same as FindLayer, but it takes the last empty mechanical layer when there is none. }
Function MakeLayer(Board : IPCB_Board) : Integer;
Var
    I     : Integer;
    Layer : IPCB_MechanicalLayer;
Begin
    Result := FindLayer(Board);
    If Result > 0 Then Exit;
    For I := cLayers DownTo 1 Do
    Begin
        Layer := Board.LayerStack_V7.LayerObject_V7[ILayer.MechanicalLayer(I)];
        If Not Layer.MechanicalLayerEnabled Then
            If ThingsOn(Board, I, True).Count = 0 Then
            Begin
                Layer.MechanicalLayerEnabled := True;
                Layer.Name := cLayerName;
                Result := I;
                Exit;
            End;
    End;
End;

Procedure RemoveMarks(Board : IPCB_Board);
Var
    Number : Integer;
    I      : Integer;
    Found  : TInterfaceList;
Begin
    Number := FindLayer(Board);
    If Number = 0 Then Exit;
    Found := ThingsOn(Board, Number, False);
    For I := 0 To Found.Count - 1 Do Board.RemovePCBObject(Found.Items[I]);
End;

Procedure AddMark(Board : IPCB_Board; Layer : Integer; X, Y : TCoord; Row : Integer; Text : String);
Var
    Arc   : IPCB_Arc;
    Words : IPCB_Text;
Begin
    If Row = 0 Then
    Begin
        Arc := PCBServer.PCBObjectFactory(eArcObject, eNoDimension, eCreate_Default);
        Arc.XCenter := X;
        Arc.YCenter := Y;
        Arc.Radius := MMsToCoord(cRadius);
        Arc.LineWidth := MMsToCoord(cLine);
        Arc.StartAngle := 0;
        Arc.EndAngle := 360;
        Arc.Layer := Layer;
        Board.AddPCBObject(Arc);
    End;
    Words := PCBServer.PCBObjectFactory(eTextObject, eNoDimension, eCreate_Default);
    Words.XLocation := X + MMsToCoord(cRadius * 1.3);
    Words.YLocation := Y - MMsToCoord(Row * cText * 1.5);
    Words.Text := Text;
    Words.Size := MMsToCoord(cText);
    Words.Width := MMsToCoord(cText / 8);
    Words.Layer := Layer;
    Board.AddPCBObject(Words);
End;

Procedure Refresh(Board : IPCB_Board);
Begin
    Board.ViewManager_UpdateLayerTabs;
    Board.ViewManager_FullUpdate;
    Client.SendMessage('PCB:Zoom', 'Action=Redraw', 255, Client.CurrentView);
End;

Procedure CheckBoard;
Var
    Board : IPCB_Board;
    Doc   : IServerDocument;
    Exe   : String;
    Code  : Integer;
Begin
    Board := PCBServer.GetCurrentPCBBoard;
    If Board = Nil Then
    Begin
        ShowInfo('Open a board first.');
        Exit;
    End;
    Doc := Client.GetDocumentByPath(Board.FileName);
    If (Doc = Nil) Or Doc.Modified Or (Not FileExists(Board.FileName)) Then
    Begin
        ShowInfo('Save the board first. sipi reads the saved file.');
        Exit;
    End;
    Exe := ProgramFile(0);
    If Exe = '' Then Exit;
    { An old list must not be taken for the new one. }
    If FileExists(DataFile('sipi-marks.txt')) Then DeleteFile(DataFile('sipi-marks.txt'));
    Code := RunApplication('"' + Exe + '" "' + Board.FileName + '" --marks "' + DataFile('sipi-marks.txt') + '"');
    If Code <> 0 Then ShowError('sipi could not start. ' + GetErrorMessage(Code));
End;

Procedure ShowProblems;
Var
    Board  : IPCB_Board;
    Lines  : TStringList;
    Line   : String;
    Text   : String;
    Place  : String;
    Before : String;
    X, Y   : Integer;
    I      : Integer;
    Row    : Integer;
    Layer  : Integer;
Begin
    Board := PCBServer.GetCurrentPCBBoard;
    If Board = Nil Then
    Begin
        ShowInfo('Open a board first.');
        Exit;
    End;
    If Not FileExists(DataFile('sipi-marks.txt')) Then
    Begin
        ShowInfo('There are no results yet. Run CheckBoard and wait until sipi shows its report.');
        Exit;
    End;
    Lines := TStringList.Create;
    Try
        Lines.LoadFromFile(DataFile('sipi-marks.txt'));
        If Lines.Count < 2 Then Exit;
        If AnsiUpperCase(Lines[0]) <> AnsiUpperCase(ExtractFileName(Board.FileName)) Then
        Begin
            ShowInfo('The last results are for ' + Lines[0] + '. Run CheckBoard for this board.');
            Exit;
        End;
        Layer := MakeLayer(Board);
        If Layer = 0 Then
        Begin
            ShowInfo('Every mechanical layer is in use, so there is no free one for the marks.');
            Exit;
        End;
        PCBServer.PreProcess;
        Try
            RemoveMarks(Board);
            Before := '';
            Row := 0;
            For I := 2 To Lines.Count - 1 Do
            Begin
                Line := Lines[I];
                If Line = '' Then Continue;
                X := StrToInt(NextField(Line));
                Y := StrToInt(NextField(Line));
                Text := NextField(Line);
                { Problems at the same place get their labels below each other. }
                Place := IntToStr(X) + ' ' + IntToStr(Y);
                If Place = Before Then Row := Row + 1 Else Row := 0;
                Before := Place;
                AddMark(Board, ILayer.MechanicalLayer(Layer), Board.XOrigin + MMsToCoord(X / 1000),
                        Board.YOrigin + MMsToCoord(Y / 1000), Row, Text);
            End;
        Finally
            PCBServer.PostProcess;
        End;
        Board.LayerIsDisplayed[ILayer.MechanicalLayer(Layer)] := True;
        Refresh(Board);
        If Lines[1] <> '' Then ShowInfo(Lines[1])
        Else If Lines.Count = 2 Then ShowInfo('sipi found no problems.');
    Finally
        Lines.Free;
    End;
End;

Procedure ClearProblems;
Var
    Board : IPCB_Board;
Begin
    Board := PCBServer.GetCurrentPCBBoard;
    If Board = Nil Then Exit;
    PCBServer.PreProcess;
    Try
        RemoveMarks(Board);
    Finally
        PCBServer.PostProcess;
    End;
    Refresh(Board);
End;
